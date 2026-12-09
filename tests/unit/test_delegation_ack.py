"""Accepted input -> local speech queue and independently running supervisor."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pipecat.frames.frames import (
    InterruptionFrame, LLMContextFrame, LLMFullResponseEndFrame,
    LLMFullResponseStartFrame, LLMTextFrame, TTSAudioRawFrame, TTSSpeakFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.workers.runner import WorkerRunner

from jarvis.bot.delegation_ack import ACK_RESPONSE, LocalAcknowledgement, local_ack_enabled
from jarvis.bot.providers import TTSConfigError
from jarvis.bot.pipeline import request_bound_service
from jarvis.prompts import LOCAL_ACK_SENTENCE
from tests.integration import test_bot_wiring as _bot_wiring
from tests.integration.test_bot_wiring import FakeTransport, _system_prompt_of
from jarvis.bot.pipeline import build_pipeline
from jarvis.bot.local_tts import LocalSpeechTTSService
from jarvis.prompts import LOCAL_ACK_GUIDANCE
from tests.unit.test_current_request_arrival import fixture, user_context
from tests.unit.test_subscription_voice_failure_order import RecordingTTS, Tap

fakes = _bot_wiring.fakes
runtime = _bot_wiring.runtime

DOWN = FrameDirection.DOWNSTREAM


def test_switch_requires_local_synthesis(monkeypatch):
    settings = SimpleNamespace(jarvis_tts_provider="kokoro")
    monkeypatch.delenv("JARVIS_LOCAL_ACK_ENABLED", raising=False)
    assert not local_ack_enabled(settings)
    monkeypatch.setenv("JARVIS_LOCAL_ACK_ENABLED", "1")
    assert local_ack_enabled(settings)
    settings.jarvis_local_tts_url = "https://speech.example.org"
    assert not local_ack_enabled(settings)
    settings.jarvis_local_tts_url = None
    # The removed cloud provider's value is refused by the provider factory
    # (as at startup), so there is no non-local provider left to switch off for.
    settings.jarvis_tts_provider = "elevenlabs"
    with pytest.raises(TTSConfigError, match="was removed"):
        local_ack_enabled(settings)


def test_enabled_app_build_wires_the_same_ack_to_turns_and_local_tts(runtime, fakes, monkeypatch):
    monkeypatch.setenv("JARVIS_LOCAL_ACK_ENABLED", "1")
    # The shared `fakes` fixture stands a fake in for the speech client; this
    # test is about the real one.
    monkeypatch.setattr("jarvis.bot.local_tts.LocalSpeechTTSService", LocalSpeechTTSService)
    runtime.settings.jarvis_tts_provider = "kokoro"
    runtime.settings.jarvis_local_tts_voice = "fixture"
    pipeline, _, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    ack = runtime.foreground_requests.local_ack
    assert pipeline.processors.count(ack) == 1
    assert isinstance(pipeline.processors[pipeline.processors.index(ack) + 1], LocalSpeechTTSService)
    assert LOCAL_ACK_GUIDANCE in _system_prompt_of(aggregators)


async def test_accepted_once_ignores_repeated_context_typed_and_stop():
    owner, _ = fixture()
    ack = owner.local_ack = LocalAcknowledgement(enable_direct_mode=True)
    ack.push_frame = AsyncMock()
    frame = await user_context(owner, "Check Berlin weather", "first")
    await owner.before_push(owner.user_aggregator, frame)
    await user_context(owner, "Stop this task", "second")
    await user_context(owner, "stop talking", "third")
    await owner.accept_typed("Synthetic typed input", "fourth", "typed:uuid")
    from pipecat.processors.aggregators.llm_context import LLMContext
    await owner.before_push(owner.user_aggregator, LLMContextFrame(
        LLMContext([{"role": "user", "content": "Synthetic typed input"}])))
    await user_context(owner, "Check Berlin weather", "fifth")
    frames = [c.args[0] for c in ack.push_frame.await_args_list]
    assert len(frames) == 2
    assert all(isinstance(f, TTSSpeakFrame) and f.text == LOCAL_ACK_SENTENCE
               and not f.append_to_context for f in frames)


@pytest.mark.parametrize("parts, expected", [
    (["One mo", "ment, checking that now. The answer is four."], " The answer is four."),
    (["Checking Berlin's weather now."], ""),
    (["Checking accounts earn interest now."], "Checking accounts earn interest now."),
    (["Checking."], ""),
    (["One moment in history changed everything."], "One moment in history changed everything."),
    (["Normal answer with a number: 3.14."], "Normal answer with a number: 3.14."),
    ([], ""),
])
async def test_model_preamble_is_muted_and_substantive_text_preserved(parts, expected):
    ack = LocalAcknowledgement(enable_direct_mode=True)
    ack.push_frame = AsyncMock()
    start = LLMFullResponseStartFrame()
    start.metadata[ACK_RESPONSE] = True
    await ack.process_frame(start, DOWN)
    for part in parts:
        await ack.process_frame(LLMTextFrame(part), DOWN)
    await ack.process_frame(LLMFullResponseEndFrame(), DOWN)
    frames = [c.args[0] for c in ack.push_frame.await_args_list if isinstance(c.args[0], LLMTextFrame)]
    assert "".join(f.text for f in frames if not f.skip_tts) == expected
    assert "".join(f.text for f in frames) == "".join(parts)


async def test_interruption_discards_partial_prefix_and_next_response_is_independent():
    ack = LocalAcknowledgement(enable_direct_mode=True)
    ack.push_frame = AsyncMock()
    start = LLMFullResponseStartFrame()
    start.metadata[ACK_RESPONSE] = True
    for frame in (start, LLMTextFrame("One mo"), InterruptionFrame(),
                  LLMFullResponseStartFrame(), LLMTextFrame("One moment.")):
        await ack.process_frame(frame, DOWN)
    texts = [c.args[0] for c in ack.push_frame.await_args_list if isinstance(c.args[0], LLMTextFrame)]
    assert [(f.text, f.skip_tts) for f in texts] == [("One moment.", None)]


async def test_routing_executes_while_ack_audio_is_open_and_barge_in_cancels_it():
    owner, _ = fixture()
    ack = owner.local_ack = LocalAcknowledgement()
    generating, routed, stopped, ready = (asyncio.Event() for _ in range(4))
    release_audio = asyncio.Event()

    class HeldSpeech(RecordingTTS):
        async def run_tts(self, text, context_id):
            self.spoken.append(text)
            try:
                yield TTSAudioRawFrame(audio=b"\x00\x00" * 240, sample_rate=24000,
                                       num_channels=1, context_id=context_id)
                generating.set()
                await release_audio.wait()
            finally:
                stopped.set()

    class RouteProbe(Tap):
        async def process_frame(self, frame, direction):
            if isinstance(frame, LLMContextFrame):
                await self.push_frame(LLMFullResponseStartFrame())
                await self.push_frame(LLMTextFrame("One moment, checking that now."))
                await self.push_frame(LLMFullResponseEndFrame())
                routed.set()
            else:
                await super().process_frame(frame, direction)

    tts, output = HeldSpeech(), Tap(ready)
    router = request_bound_service(RouteProbe, owner)()
    worker = PipelineWorker(Pipeline([router, ack, tts, output]), params=PipelineParams(),
                            cancel_on_idle_timeout=False)
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await asyncio.wait_for(ready.wait(), 5)
        turn = await user_context(owner, "Check the weather", "first")
        await worker.queue_frame(turn)
        await asyncio.wait_for(asyncio.gather(generating.wait(), routed.wait()), 5)
        assert not stopped.is_set()
        await worker.queue_frame(InterruptionFrame())
        await asyncio.wait_for(stopped.wait(), 5)
        assert tts.spoken == [LOCAL_ACK_SENTENCE]
    finally:
        release_audio.set()
        await worker.cancel()
        await asyncio.wait_for(running, 5)


@pytest.mark.parametrize("streaming", [False, True], ids=["buffered", "streamed"])
async def test_real_voice_bridge_tool_dispatch_and_local_synthesis_once(monkeypatch, fresh_db, streaming):
    from jarvis.bot import subscription_llm as voice
    from jarvis.privacy_policy import DataPolicy
    from tests.unit.test_subscription_voice import Native
    from tests.unit.test_subscription_voice_streaming import StreamNative, context, route

    class BufferedTool(Native):
        async def execute_request(self, *args):
            result = await super().execute_request(*args)
            result.choices[0].message.content = LOCAL_ACK_SENTENCE
            return result

    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "0")
    monkeypatch.setenv("JARVIS_VOICE_STREAMING_ENABLED", "1" if streaming else "0")
    monkeypatch.setenv("JARVIS_VOICE_PRESTART_ENABLED", "0")
    native = StreamNative(texts=("One moment, ", "checking that now."), tool=True) if streaming else BufferedTool(tool=True)
    monkeypatch.setattr(voice, "make_route_client", lambda _: native)
    owner, _ = fixture()
    ack = owner.local_ack = LocalAcknowledgement()
    bridge = request_bound_service(voice.SubscriptionVoiceLLMService, owner)(
        resolved=route(streaming=streaming),
        policy_for_context=lambda _: DataPolicy("approved_external", "synthetic fixture"))
    bridge.register_function("fixture_clock", AsyncMock())
    dispatched = asyncio.Event()

    async def dispatch(calls):
        assert [c.function_name for c in calls] == ["fixture_clock"]
        dispatched.set()

    bridge.run_function_calls = dispatch
    ready, ended = asyncio.Event(), asyncio.Event()

    class EndTap(Tap):
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, LLMFullResponseEndFrame):
                ended.set()

    tts = RecordingTTS()
    worker = PipelineWorker(Pipeline([bridge, ack, tts, EndTap(ready)]),
                            params=PipelineParams(), cancel_on_idle_timeout=False)
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    await runner.add_workers(worker)
    running = asyncio.create_task(runner.run())
    try:
        await asyncio.wait_for(ready.wait(), 5)
        turn = await user_context(owner, "Read the synthetic clock.", "first")
        turn.context = context()
        await worker.queue_frame(turn)
        await asyncio.wait_for(asyncio.gather(dispatched.wait(), ended.wait()), 5)
        assert tts.spoken == [LOCAL_ACK_SENTENCE]
    finally:
        await worker.cancel()
        await asyncio.wait_for(running, 5)
