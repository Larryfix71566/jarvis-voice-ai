"""WS-44 / CX-47. Synthetic final delivery through the installed SDK hooks."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import LLMContextFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.tests.utils import SleepFrame, run_test

from jarvis.bot import pipeline
from jarvis.bot.local_hearing import BLOCK, LocalHearing
from jarvis.bot.ws_transport import ClientMessageProcessor
from tests.integration import test_bot_wiring as wiring

runtime = wiring.runtime
fakes = wiring.fakes


async def test_one_authorized_request_per_local_final(runtime, fakes):
    runtime.settings.jarvis_stt_provider = "local"
    runtime.settings.jarvis_local_asr_dir = None
    client = ClientMessageProcessor()
    hearing = client.local_hearing = LocalHearing(None)
    built, _, pair, _ = pipeline.build_pipeline(wiring.FakeTransport(), runtime, client_messages=client)
    # Stop at the real context output, before any model or tool. Count both
    # context deliveries and their bound request IDs, not stop callbacks.
    chain = built.processors[built.processors.index(hearing):built.processors.index(pair.user()) + 1]
    text = "Show the demo."
    frames, _ = await run_test(Pipeline(chain), frames_to_send=[
        TranscriptionFrame("Show the draft.", "local", "one", finalized=False),
        TranscriptionFrame(text, "local", "one", finalized=True),
        SleepFrame(sleep=0.1),
        TranscriptionFrame(text, "local", "one", finalized=True),
        TranscriptionFrame("Show the correction.", "local", "one", finalized=True),
        SleepFrame(sleep=0.1),
        TranscriptionFrame(text, "local", "two", finalized=True),
        SleepFrame(sleep=0.1),
        TranscriptionFrame(text, "local", "one", finalized=True),
        SleepFrame(sleep=0.1),
    ])
    requests = [frame.metadata[pipeline._FOREGROUND_FRAME_KEY] for frame in frames
                if isinstance(frame, LLMContextFrame)]
    assert [r.input_timestamp for r in requests] == ["one", "two"]
    assert len({r.request_id for r in requests}) == runtime.foreground_requests.sequence == 2
    assert [m["content"] for m, _ in runtime.foreground_requests.boundaries] == [text, text]


def local():
    hearing = LocalHearing(None)
    hearing.holder = SimpleNamespace(credential_prompted=False, account_info=False)
    hearing.push_frame = AsyncMock()
    hearing.decoder.decode = AsyncMock(return_value="Show the demo.")
    hearing.audio.extend(bytes(BLOCK))
    hearing.active = True
    return hearing


async def test_repeated_endpoint_claims_audio_once_and_rearms_on_new_speech(monkeypatch):
    hearing = local()
    stamps = iter(["first", "second"])
    monkeypatch.setattr("jarvis.bot.local_hearing.time_now_iso8601", lambda: next(stamps))
    monkeypatch.setattr("jarvis.bot.local_hearing.hidden_speech", AsyncMock(return_value=False))
    await asyncio.gather(hearing.finalize(0), hearing.finalize(0))
    await hearing.finalize(0)
    hearing.decoder.decode.assert_awaited_once()
    hearing.push_frame.assert_awaited_once()
    # Complete the VAD transition, then speak the very same words again.
    vad = SimpleNamespace(analyze_audio=AsyncMock(side_effect=[
        VADState.QUIET, VADState.SPEAKING, VADState.QUIET]))
    await hearing.feed(vad, bytes(3 * BLOCK), 0)
    assert [call.args[0].timestamp for call in hearing.push_frame.await_args_list] == ["first", "second"]


async def test_late_decode_after_cancellation_cannot_dispatch():
    hearing = local()

    async def cancelled(_pcm):
        hearing.invalidate()
        return "Show the demo."

    hearing.decoder.decode.side_effect = cancelled
    await hearing.finalize(0)
    await hearing.finalize(0)
    hearing.push_frame.assert_not_awaited()
    hearing.decoder.decode.assert_awaited_once()


async def test_unverified_speaker_cannot_replay_an_endpoint():
    hearing = local()
    hearing.verified = AsyncMock(return_value=False)
    await hearing.finalize(0)
    await hearing.finalize(0)
    hearing.decoder.decode.assert_not_awaited()
    hearing.push_frame.assert_not_awaited()


async def test_old_final_stays_consumed_across_turns_and_cancellation():
    hearing = local()

    owner = pipeline.ForegroundRequests(None, "fixture", "generation")
    owner.input_source, owner.user_aggregator = hearing, object()
    owner.announce = AsyncMock()
    messages = []
    issued = []

    async def deliver(frame):
        await owner.before_push(hearing, frame)
        messages.append({"role": "user", "content": frame.text})
        context = LLMContextFrame(SimpleNamespace(get_messages=lambda: messages))
        await owner.before_push(owner.user_aggregator, context)
        issued.append(context.metadata[pipeline._FOREGROUND_FRAME_KEY].request_id)

    hearing.push_frame.side_effect = deliver

    async def emit(stamp, words="Show the demo."):
        await hearing._emit_local(TranscriptionFrame(words, "local", stamp, finalized=True))

    await emit("first")
    for index in range(130):
        hearing.reset_audio()
        await emit(f"later-{index}")
        if index in (62, 63, 64, 129):
            await emit("first")
            await emit("first", "Corrected demo.")
            assert hearing.push_frame.await_count == index + 2

    hearing.invalidate()
    hearing.reset_audio()
    await emit("first")
    assert hearing.push_frame.await_count == 131
    await emit("fresh")
    assert hearing.push_frame.await_count == 132
    assert len(set(issued)) == owner.sequence == 132

    another = local()
    await another._emit_local(TranscriptionFrame("Show the demo.", "local", "first", finalized=True))
    another.push_frame.assert_awaited_once()


async def test_concurrent_duplicate_is_consumed_before_delivery():
    hearing = local()
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(frame):
        started.set()
        await release.wait()

    hearing.push_frame.side_effect = delayed
    first = asyncio.create_task(hearing._emit_local(
        TranscriptionFrame("Show the demo.", "local", "one", finalized=True)))
    try:
        await asyncio.wait_for(started.wait(), 1)
        await asyncio.wait_for(hearing._emit_local(
            TranscriptionFrame("Late correction.", "local", "one", finalized=True)), 1)
    finally:
        release.set()
        await first
    hearing.push_frame.assert_awaited_once()
