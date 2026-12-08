"""WS-43: what is said, and what enters context, when a voice turn fails.

The first half drives REAL pipecat pieces in production order

    SubscriptionVoiceLLMService -> ReplyGuard -> TranscriptLogger -> TTS
        -> (tap standing in for transport.output()) -> assistant aggregator

with the context type and source policy the pipeline builds
(jarvis/bot/pipeline.py). Only inference and audio are fake: the native
client is the fake the streaming tests already use, and the TTS is a real
pipecat TTSService subclass that records what it is asked to synthesize.
The second half pins the frames the service itself pushes, with the mocked
fixture the streaming tests use. No CLI, network API or audio device.
"""
from __future__ import annotations

import asyncio
import copy
import logging

import pytest
from pipecat.frames.frames import (
    AggregatedTextFrame, ErrorFrame, Frame, InterruptionFrame,
    LLMAssistantPushAggregationFrame, LLMContextFrame, LLMFullResponseEndFrame,
    LLMFullResponseStartFrame, LLMTextFrame, StartFrame, TTSAudioRawFrame,
    TTSSpeakFrame, TTSStartedFrame, TTSStoppedFrame, TTSTextFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.tts_service import TTSService
from pipecat.workers.runner import WorkerRunner
from unittest.mock import AsyncMock, Mock

from jarvis.bot import subscription_llm as voice
from jarvis.bot.local_tts import LocalSpeechTTSService
from jarvis.bot.transcript_log import TranscriptLogger
from jarvis.bot.voice_guidance import ReplyGuard, VoiceTurnState
from jarvis.model_routing import resolve_model_route
from jarvis.privacy_policy import DataPolicy
from jarvis.prompts import VOICE_REQUEST_FAILED_SPOKEN
from jarvis.voice_sources import UNKNOWN, VoiceSources, bound_context_type
from tests.unit import test_local_tts_client, test_subscription_voice_streaming
from tests.unit.test_subscription_voice import Native
from tests.unit.test_subscription_voice_streaming import (
    STREAM_ENV, StreamNative, context as fixture_context, route, text_chunk,
)

# Fixtures of the existing test files, reused under local names: the mocked
# service builder of the streaming tests and the fake local speech server.
mocked_service = test_subscription_voice_streaming.setup
speech_server = test_local_tts_client.fake

APPROVED = DataPolicy("approved_external", "synthetic-fixture")
# At least one complete sentence, then a tail the reply guard holds back.
DELTAS = ("First sentence. ", "Second one. ", "And an unfinished ta")
SENTENCES = ["First sentence.", "Second one.", "And an unfinished ta"]
PARTIAL = "First sentence. Second one. And an unfinished ta"
FAILED = VOICE_REQUEST_FAILED_SPOKEN
FAILED_MESSAGE = {"role": "assistant", "content": FAILED}


class BreaksMidStream(StreamNative):
    """The streaming fake, except the stream raises after its text deltas.

    With ``then``, only the first request breaks; later ones stream ``then``
    to the end as the plain fake does.
    """

    def __init__(self, *, texts=DELTAS, then=None):
        super().__init__(texts=texts)
        self.then = then

    async def execute_request(self, request, resolved, args):
        if self.then is not None and self.requests:
            self.texts = self.then
            return await super().execute_request(request, resolved, args)
        self.requests.append((request, copy.deepcopy(args)))

        async def chunks():
            for text in self.texts:
                yield text_chunk(text)
            raise RuntimeError("PRIVATE_PROVIDER_ERROR_CANARY")
        return chunks()


class RecordingTTS(TTSService):
    """Real pipecat TTSService, built with the flags LocalSpeechTTSService uses.

    ``spoken`` is the text pipecat asks it to synthesize, in request order.
    """

    def __init__(self):
        super().__init__(push_start_frame=True, push_stop_frames=True)
        self.spoken: list[str] = []

    def can_generate_metrics(self) -> bool:
        return False

    async def run_tts(self, text, context_id):
        self.spoken.append(text)
        yield TTSAudioRawFrame(audio=b"\x00\x00" * 8, sample_rate=self.sample_rate,
                               num_channels=1, context_id=context_id)


class Tap(FrameProcessor):
    def __init__(self, ready: asyncio.Event | None = None):
        super().__init__()
        self.down: list[Frame] = []
        self.up: list[Frame] = []
        self._ready = ready

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        (self.down if direction == FrameDirection.DOWNSTREAM else self.up).append(frame)
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame) and self._ready is not None:
            self._ready.set()


def of(frames, *kinds):
    return [frame for frame in frames if isinstance(frame, kinds)]


def sentences(frames):
    """The sentence frames a TTS emits before synthesis (TTSTextFrame subclasses them)."""
    return [frame for frame in frames if type(frame) is AggregatedTextFrame]


class Rig:
    """LLM -> ReplyGuard -> TranscriptLogger -> TTS -> tap -> assistant aggregator."""

    def __init__(self, monkeypatch, native, *, streaming=True, tts=None, resolved=None):
        monkeypatch.setattr(voice, "make_route_client", lambda _: native)
        self.native = native
        self.sources = VoiceSources()
        system = {"role": "system", "content": "Synthetic test only."}
        self.sources.bind(system, APPROVED)
        # As jarvis/bot/pipeline.py builds it: every message added to the
        # context is classified by the session's source policy.
        self.context = bound_context_type()(
            sources=self.sources, messages=[system], tools=fixture_context().tools)
        self.service = voice.SubscriptionVoiceLLMService(
            resolved=resolved or route(streaming=streaming), sources=self.sources)
        self.service.register_function("fixture_clock", AsyncMock())
        # Same constructor arguments as build_pipeline; "log" is its default mode.
        self.guard = ReplyGuard(VoiceTurnState(), mode="log", on_correct=AsyncMock(),
                                session_id="s1", is_sensitive=lambda: False)
        self.tts = tts or RecordingTTS()
        self.pair = LLMContextAggregatorPair(self.context)
        self.ready = asyncio.Event()
        self.head, self.llm_out, self.out = Tap(self.ready), Tap(), Tap()
        self.worker = PipelineWorker(Pipeline([
            self.head, self.service, self.llm_out, self.guard,
            TranscriptLogger(session_id="s1"), self.tts, self.out, self.pair.assistant(),
        ]), params=PipelineParams(), cancel_on_idle_timeout=False)
        self._running = None
        self._turns = 0

    async def __aenter__(self):
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        self._running = asyncio.create_task(runner.run(self.worker))
        await asyncio.wait_for(self.ready.wait(), timeout=5)
        return self

    async def __aexit__(self, *exc):
        await self.worker.cancel()
        try:
            await asyncio.wait_for(self._running, timeout=5)
        except Exception:
            logging.getLogger(__name__).debug("worker did not stop cleanly", exc_info=True)

    def _size(self):
        return (len(self.llm_out.down), len(self.out.down), len(self.head.up),
                len(self.context.get_messages()))

    async def settle(self, predicate, timeout=5.0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if loop.time() > deadline:
                raise AssertionError(
                    f"condition not reached: spoken={self.spoken()} assistant={self.assistant()}")
            await asyncio.sleep(0.01)
        # Then wait until no frame moves and no message lands for 100 ms.
        quiet, last = 0, self._size()
        while quiet < 10:
            await asyncio.sleep(0.01)
            quiet, last = (quiet + 1, last) if self._size() == last else (0, self._size())

    async def start_turn(self, text="Read the synthetic clock."):
        user = {"role": "user", "content": text}
        self.sources.bind(user, APPROVED)
        self.context.add_message(user)
        self._turns += 1
        await self.worker.queue_frame(LLMContextFrame(self.context))

    async def turn(self, text="Read the synthetic clock."):
        """One user turn, run until the response end has left the TTS."""
        await self.start_turn(text)
        ends = self._turns
        await self.settle(lambda: len(of(self.out.down, LLMFullResponseEndFrame)) == ends)

    def spoken(self):
        """Text handed to the TTS for synthesis, in order."""
        if isinstance(self.tts, RecordingTTS):
            return list(self.tts.spoken)
        return [frame.text for frame in sentences(self.out.down)]

    def emitted(self):
        """Spoken text in the order the TTS service emits it downstream."""
        return [frame.text for frame in of(self.out.down, TTSTextFrame)]

    def assistant(self):
        """Committed assistant messages with the source policy of each."""
        return [(dict(message), self.sources.message_policy(message))
                for message in self.context.get_messages() if message.get("role") == "assistant"]

    def errors(self):
        return [frame.error for frame in of(self.head.up, ErrorFrame)]


@pytest.fixture
def rig(monkeypatch, fresh_db):
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "0")
    for name in (STREAM_ENV, "JARVIS_VOICE_PRESTART_ENABLED", "JARVIS_VOICE_EFFORT"):
        monkeypatch.delenv(name, raising=False)
    no_api = Mock(side_effect=AssertionError("API client created"))
    monkeypatch.setattr("openai.AsyncOpenAI", no_api)

    def build(native, **kwargs):
        return Rig(monkeypatch, native, **kwargs)
    yield build
    no_api.assert_not_called()


# -- the buffered failure as it is today (the reference for invariant C) ------

async def test_buffered_failure_commits_the_fixed_sentence_alone_and_unclassified(rig):
    async with rig(Native(fail=True), streaming=False) as r:
        await r.turn()
        assert r.spoken() == [FAILED] and r.emitted() == [FAILED]
        assert r.assistant() == [(FAILED_MESSAGE, UNKNOWN)]
        # No host source registered the sentence, so the session floor rises.
        assert r.sources.floor.level == "confidential"
        assert r.errors() == ["Subscription voice request unavailable"]


async def test_streaming_failure_before_any_text_is_the_buffered_failure(rig):
    async with rig(BreaksMidStream(texts=())) as r:
        await r.turn()
        assert r.spoken() == [FAILED]
        assert r.assistant() == [(FAILED_MESSAGE, UNKNOWN)]
        assert [type(f) for f in of(r.llm_out.down, LLMFullResponseStartFrame, TTSSpeakFrame,
                LLMTextFrame, LLMFullResponseEndFrame, LLMAssistantPushAggregationFrame)] == [
            LLMFullResponseStartFrame, TTSSpeakFrame, LLMFullResponseEndFrame]


# -- a successful streamed turn (the reference for invariant B) ---------------

async def streamed_success(rig):
    async with rig(StreamNative(texts=DELTAS)) as r:
        await r.turn()
        return r.spoken(), r.assistant(), r.sources.floor.level


async def test_streamed_success_reference(rig):
    spoken, assistant, floor = await streamed_success(rig)
    assert spoken == SENTENCES
    assert [message for message, _ in assistant] == [{"role": "assistant", "content": PARTIAL}]
    assert assistant[0][1].level == "approved_external" and assistant[0][1] != UNKNOWN
    assert floor == "approved_external"


# -- the mid-stream failure ---------------------------------------------------

async def midstream_failure(r):
    await r.start_turn()
    await r.settle(lambda: FAILED in r.emitted()
                   and len(of(r.out.down, LLMFullResponseEndFrame)) == 1)


async def test_midstream_failure_speaks_streamed_text_first_and_failure_sentence_last(rig):
    """A: every streamed text reaches the TTS before the fixed sentence."""
    async with rig(BreaksMidStream()) as r:
        await midstream_failure(r)
        assert r.spoken() == SENTENCES + [FAILED]
        assert r.emitted() == SENTENCES + [FAILED]
        assert r.spoken().count(FAILED) == 1 and r.spoken()[-1] == FAILED
        # The audio leaves in the same order: one block per synthesis request.
        audio = of(r.out.down, TTSAudioRawFrame)
        assert len(audio) == 4 and audio[-1].context_id != audio[0].context_id
        assert len({frame.context_id for frame in audio[:3]}) == 1
        assert r.errors() == ["Subscription voice request unavailable"]


async def test_midstream_failure_commits_the_partial_reply_as_a_successful_turn_would(rig):
    """B: the partial text is its own message, classified by the registered prefix."""
    _, reference, _ = await streamed_success(rig)
    async with rig(BreaksMidStream()) as r:
        await midstream_failure(r)
        partial = r.assistant()[0]
        assert partial == reference[0]
        assert partial[0] == {"role": "assistant", "content": PARTIAL}
        assert partial[1] != UNKNOWN and partial[1].level == "approved_external"
        assert FAILED not in partial[0]["content"]
        assert r.sources.texts == []  # the registered prefix was consumed by this message


async def test_midstream_failure_treats_the_fixed_sentence_as_the_buffered_failure_does(rig):
    """C: same committed message, same classification, same floor as buffered."""
    async with rig(Native(fail=True), streaming=False) as buffered:
        await buffered.turn()
        reference, floor = buffered.assistant(), buffered.sources.floor
    async with rig(BreaksMidStream()) as r:
        await midstream_failure(r)
        assert len(r.assistant()) == 2
        assert r.assistant()[1:] == reference == [(FAILED_MESSAGE, UNKNOWN)]
        assert r.sources.floor == floor


async def test_midstream_failure_leaves_nothing_behind_for_the_next_reply(rig):
    """The fixed sentence is committed in its own turn, not carried into the next."""
    async with rig(BreaksMidStream(then=("Recovered.",))) as r:
        await midstream_failure(r)
        await r.start_turn("Try again.")
        await r.settle(lambda: len(r.assistant()) == 3)
        assert [message["content"] for message, _ in r.assistant()] == [
            PARTIAL, FAILED, "Recovered."]
        assert r.spoken() == SENTENCES + [FAILED, "Recovered."]
        assert r.assistant()[2][1] != UNKNOWN


async def test_midstream_failure_pushes_one_response_start_and_one_end(rig):
    """E, through the real pipeline: the order the service pushes its frames."""
    async with rig(BreaksMidStream()) as r:
        await midstream_failure(r)
        kinds = (LLMFullResponseStartFrame, LLMTextFrame, TTSSpeakFrame,
                 LLMFullResponseEndFrame, LLMAssistantPushAggregationFrame)
        assert [type(frame) for frame in of(r.llm_out.down, *kinds)] == [
            LLMFullResponseStartFrame, LLMTextFrame, LLMTextFrame, LLMTextFrame,
            LLMFullResponseEndFrame, TTSSpeakFrame, LLMAssistantPushAggregationFrame]


# -- barge-in -----------------------------------------------------------------

async def test_barge_in_midstream_speaks_no_failure_sentence(rig):
    """D: an interruption while the reply streams says nothing more."""
    native = StreamNative(hold_after_first=True)
    async with rig(native) as r:
        await r.start_turn()
        await asyncio.wait_for(native.first_sent.wait(), 5)
        await r.settle(lambda: len(of(r.llm_out.down, LLMTextFrame)) == 1)
        await r.worker.queue_frame(InterruptionFrame())
        await r.settle(lambda: len(of(r.llm_out.down, LLMFullResponseEndFrame)) == 1)
        assert FAILED not in r.spoken() and FAILED not in r.emitted()
        assert not of(r.llm_out.down, TTSSpeakFrame, LLMAssistantPushAggregationFrame)
        assert len(of(r.llm_out.down, LLMFullResponseStartFrame)) == 1
        assert r.errors() == []
        assert all(FAILED not in message["content"] for message, _ in r.assistant())


# -- does an unclassified message make the route refuse the next turn? --------

@pytest.mark.parametrize("carry", [True, False])
async def test_turn_after_an_unclassified_assistant_message(rig, monkeypatch, request, carry):
    """The Claude subscription carries every level (2026-11-24), so the turn
    after an UNKNOWN message is sent. Before that decision it was refused."""
    if not carry:
        request.getfixturevalue("subscription_without_carry")
    monkeypatch.setenv(STREAM_ENV, "1")
    monkeypatch.setenv("JARVIS_VOICE_PRESTART_ENABLED", "0")
    native = Native(fail=True)
    async with rig(native, resolved=resolve_model_route("voice_supervisor", environ={})) as r:
        await r.turn()
        assert r.assistant() == [(FAILED_MESSAGE, UNKNOWN)]
        assert r.sources.policy_for_context(r.context).level == "confidential"
        refused = Mock(wraps=voice._log_voice_failure)
        monkeypatch.setattr(voice, "_log_voice_failure", refused)
        await r.turn("Try again.")
        assert len(native.requests) == (2 if carry else 1)
        raised = [type(call.args[0]).__name__ for call in refused.call_args_list]
        assert raised == (["RuntimeError"] if carry else ["ModelRouteError"])


# -- the frames the service itself pushes (mocked fixture, no pipeline) -------

def order_of(service):
    """Every downstream frame and error the service pushes, in one sequence."""
    order = []

    async def frame(pushed, *_args):
        order.append(pushed.text if isinstance(pushed, (LLMTextFrame, TTSSpeakFrame))
                     else type(pushed).__name__)

    async def error(**kwargs):
        order.append(("error", kwargs))
    service.push_frame = AsyncMock(side_effect=frame)
    service.push_error = AsyncMock(side_effect=error)
    service.stop_processing_metrics = AsyncMock()
    return order


START, END = "LLMFullResponseStartFrame", "LLMFullResponseEndFrame"
ERROR = ("error", {"error_msg": "Subscription voice request unavailable"})


async def test_buffered_failure_frame_sequence_is_unchanged(mocked_service):
    """F: with streaming off, exactly the frames pushed before this change."""
    service = mocked_service(Native(fail=True), streaming=False)
    order = order_of(service)
    await service.process_frame(LLMContextFrame(fixture_context()), FrameDirection.DOWNSTREAM)
    assert order == [START, ERROR, FAILED, END]
    service.stop_processing_metrics.assert_awaited_once()


@pytest.mark.parametrize("case, expected", [
    ("streamed-success", [START, "Hello. ", "How can I help?", END]),
    ("buffered-success", [START, "Synthetic clock says noon.", END]),
    ("buffered-failure", [START, ERROR, FAILED, END]),
    ("streaming-failure-before-text", [START, ERROR, FAILED, END]),
    ("midstream-failure", [START, *DELTAS, ERROR, END, FAILED,
                           "LLMAssistantPushAggregationFrame"]),
    ("cancelled", [START, "Hello. ", END]),
])
async def test_one_response_start_one_end_and_metrics_stop_on_every_path(
        mocked_service, case, expected):
    """E (and D for "cancelled"): one start, one end, metrics stopped, every path."""
    native = {
        "streamed-success": lambda: StreamNative(),
        "buffered-success": lambda: Native(),
        "buffered-failure": lambda: Native(fail=True),
        "streaming-failure-before-text": lambda: BreaksMidStream(texts=()),
        "midstream-failure": lambda: BreaksMidStream(),
        "cancelled": lambda: StreamNative(hold_after_first=True),
    }[case]()
    service = mocked_service(native, streaming=not case.startswith("buffered"))
    order = order_of(service)
    turn = asyncio.create_task(
        service.process_frame(LLMContextFrame(fixture_context()), FrameDirection.DOWNSTREAM))
    if case == "cancelled":
        await asyncio.wait_for(native.first_sent.wait(), 2)
        await asyncio.sleep(0.05)
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert FAILED not in order and ERROR not in order
    else:
        await turn
    assert order == expected
    assert order.count(START) == 1 and order.count(END) == 1
    service.stop_processing_metrics.assert_awaited_once()
    assert order.count(FAILED) == (1 if "failure" in case else 0)


# -- Step 3: a streamed reply through the local speech client ------------------

async def test_streamed_reply_through_the_local_speech_client(rig, speech_server):
    """Streaming with the local TTS provider: each sentence is one request to
    the speech service and its audio leaves in sentence order."""
    tts = LocalSpeechTTSService(base_url=speech_server.url, voice="bm_test")
    async with rig(StreamNative(), tts=tts) as r:
        await r.turn()
        assert speech_server.requests == [
            {"text": "Hello.", "voice": "bm_test"},
            {"text": "How can I help?", "voice": "bm_test"}]
        assert not of(r.head.up, ErrorFrame) and not of(r.out.down, ErrorFrame)
        blocks, audio = [], None
        for frame in of(r.out.down, AggregatedTextFrame, TTSAudioRawFrame):
            if isinstance(frame, TTSTextFrame):
                blocks[-1][2] = frame.text
            elif isinstance(frame, TTSAudioRawFrame):
                audio.append(frame)
            else:
                audio = []
                blocks.append([frame.text, audio, None])
        # Sentence, then that sentence's audio, then its spoken-text frame.
        assert [(text, done) for text, _, done in blocks] == [
            ("Hello.", "Hello."), ("How can I help?", "How can I help?")]
        for _, frames, _ in blocks:
            assert frames and sum(len(frame.audio) for frame in frames) == 400
            assert all(frame.sample_rate == 24000 and frame.num_channels == 1 for frame in frames)
        kinds = [type(frame) for frame in of(r.out.down, TTSStartedFrame, TTSStoppedFrame)]
        assert kinds == [TTSStartedFrame, TTSStoppedFrame]
        assert [message for message, _ in r.assistant()] == [
            {"role": "assistant", "content": "Hello. How can I help?"}]
        assert r.assistant()[0][1] != UNKNOWN
