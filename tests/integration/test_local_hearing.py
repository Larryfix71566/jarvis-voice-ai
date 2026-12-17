"""Mac local hearing. No model, provider, microphone or network needed."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.audio.vad.vad_analyzer import VADState
from pipecat.frames.frames import LLMContextFrame, TranscriptionFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.runner.types import WebSocketRunnerArguments
from pipecat.tests.utils import SleepFrame, run_test

from jarvis.bot import bot, pipeline
from jarvis.bot.local_hearing import (
    AUDIO, BLOCK, CANCEL, FINISH, HEADER, LocalHearing, LocalSerializer,
)
from jarvis.bot.route_status import voice_routes_message
from jarvis.bot.ws_transport import ClientMessageProcessor
from jarvis.config import Settings
from scripts.check_env import required_vars
from tests.integration import test_bot_wiring as wiring

runtime = wiring.runtime
fakes = wiring.fakes


def test_local_requires_no_cloud_key(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    assert Settings(_env_file=None, jarvis_stt_provider="local").deepgram_api_key == ""
    assert required_vars({"JARVIS_STT_PROVIDER": "local"}) == []
    with pytest.raises(ValueError):
        Settings(_env_file=None, jarvis_stt_provider="other")


@pytest.mark.parametrize("provider,header,peer,paired", [
    ("local", "local-v1", "127.0.0.1", True),
    ("deepgram", "local-v1", "127.0.0.1", False),
    ("local", None, "127.0.0.1", False),
    ("local", "local-v1", "192.0.2.1", False),
])
async def test_native_entry_and_pipeline_cannot_select_cloud(
        runtime, fakes, monkeypatch, provider, header, peer, paired):
    settings = runtime.settings
    settings.jarvis_stt_provider = provider
    settings.jarvis_local_asr_dir = None
    ws = SimpleNamespace(headers={"x-mortimer-hearing": header}, client=SimpleNamespace(host=peer))
    monkeypatch.setattr(bot, "load_settings", lambda: settings)
    cloud = Mock(side_effect=AssertionError("cloud speech"))
    monkeypatch.setattr(pipeline, "DeepgramFluxSTTService", cloud)

    async def session(transport, *, client_messages, **kwargs):
        hearing = client_messages.local_hearing
        assert hearing.paired is paired
        assert transport.input()._params.serializer.hearing is hearing
        built, *_ = pipeline.build_pipeline(wiring.FakeTransport(), runtime, client_messages=client_messages)
        assert hearing in built.processors
        assert not any(isinstance(p, wiring.FakeVAD) for p in built.processors)
        assert "capture" not in runtime.voice_routes
        notify = AsyncMock()
        await hearing.run(notify)
        assert not hearing.ready
        notify.assert_awaited_once()
        assert "Type or reconnect" in voice_routes_message(stt=hearing, voice_route=None, tts=None)["summary"]

    monkeypatch.setattr(bot, "run_session", session)
    await bot.bot(WebSocketRunnerArguments(websocket=ws, transport_type="websocket"))
    cloud.assert_not_called()


def test_local_refuses_unbound_transport(runtime, fakes):
    runtime.settings.jarvis_stt_provider = "local"
    with pytest.raises(RuntimeError, match="loopback"):
        pipeline.build_pipeline(wiring.FakeTransport(), runtime)


async def test_sdk_final_advances_once_and_finishes_turn(runtime, fakes):
    runtime.settings.jarvis_stt_provider = "local"
    runtime.settings.jarvis_local_asr_dir = None
    client = ClientMessageProcessor()
    hearing = client.local_hearing = LocalHearing(None)
    built, _, pair, _ = pipeline.build_pipeline(wiring.FakeTransport(), runtime, client_messages=client)
    # Use the installed controller and ordinary aggregator, including the
    # foreground hooks and interruption it broadcasts back up the pipeline.
    chain = built.processors[built.processors.index(hearing):built.processors.index(pair.user()) + 1]
    frames, _ = await run_test(Pipeline(chain), frames_to_send=[
        TranscriptionFrame("Hello, Mortimer!", "local", "1", finalized=True),
        SleepFrame(sleep=0.1),
        TranscriptionFrame("What is 2 plus 3?", "local", "2", finalized=True),
        SleepFrame(sleep=0.1),
    ])
    assert sum(isinstance(frame, LLMContextFrame) for frame in frames) == 2, (chain, frames, runtime.foreground_requests.sequence)
    assert runtime.foreground_requests.sequence == 2


@pytest.fixture
def hearing():
    local = LocalHearing(None)
    local.ready = True
    local.holder = SimpleNamespace(is_armed=lambda: False, credential_prompted=False)
    local.refuse = AsyncMock()
    local.push_frame = AsyncMock()
    local.decoder.decode = AsyncMock(return_value="Hello, Mortimer!")
    local.broadcast_interruption = AsyncMock()
    return local


async def test_capture_framing_and_typing_survive_failure(hearing):
    wire = LocalSerializer(hearing)
    assert await wire.deserialize(bytes.fromhex("4d48310000000000000000000102")) is None
    assert hearing.queue.get_nowait() == (0, AUDIO, b"\1\2")
    await wire.deserialize(HEADER.pack(b"MH1", FINISH, 1))
    assert hearing.queue.get_nowait() == (0, FINISH, b"")
    await wire.deserialize(HEADER.pack(b"MH1", CANCEL, 2))
    assert hearing.epoch == 1
    await wire.deserialize(HEADER.pack(b"MH1", AUDIO, 4) + bytes(12))
    assert not hearing.ready and hearing.queue.empty()
    message = await wire.deserialize(bytes.fromhex("22040a027b7d"))
    assert message.message == {}


@pytest.mark.parametrize("packet", [b"bad", bytes.fromhex("120b1a040102030420807d2801"),
                                   HEADER.pack(b"MH1", AUDIO, 0) + b"x"])
async def test_no_legacy_or_corrupt_capture(hearing, packet):
    assert await LocalSerializer(hearing).deserialize(packet) is None
    assert not hearing.ready


async def test_overload_and_epoch_fence(hearing):
    for seq in range(12):
        hearing.receive(HEADER.pack(b"MH1", AUDIO, seq) + bytes(8192))
    assert not hearing.ready and hearing.queue.empty()
    assert "overloaded" in hearing.reason
    await hearing.finalize(0)
    hearing.push_frame.assert_not_awaited()


async def test_mute_while_decoding_discards_late_final(hearing):
    async def late(_pcm):
        hearing.receive(HEADER.pack(b"MH1", CANCEL, 0))
        return "Hello, Mortimer!"
    hearing.decoder.decode = late
    await hearing.finalize(0)
    hearing.push_frame.assert_not_awaited()
    hearing.refuse.assert_not_awaited()


async def test_private_and_armed_never_emit_a_frame(hearing, caplog):
    hearing.decoder.decode.return_value = "PRIVATE_LOCAL_CANARY"
    await hearing.finalize(0)
    hearing.holder.credential_prompted = True
    hearing.decoder.decode.return_value = "Hello, Mortimer!"
    await hearing.finalize(0)
    assert hearing.refuse.await_count == 2
    hearing.push_frame.assert_not_awaited()
    assert "PRIVATE_LOCAL_CANARY" not in caplog.text


async def test_pause_preview_and_single_stop(hearing):
    hearing.playing = True
    hearing.decoder.decode.return_value = "Stop speaking."
    states = ([VADState.QUIET] * 16 + [VADState.SPEAKING] * 25 +
              [VADState.STOPPING] * 26 + [VADState.SPEAKING] * 5 + [VADState.QUIET])
    vad = SimpleNamespace(analyze_audio=AsyncMock(side_effect=states))
    await hearing.feed(vad, bytes(BLOCK * len(states)), 0)
    assert hearing.decoder.decode.await_count == 2
    hearing.broadcast_interruption.assert_awaited_once()
    hearing.push_frame.assert_not_awaited()


async def test_worker_crash_revokes_readiness_and_reaps(hearing):
    exited = asyncio.Event()
    hearing.decoder.start = AsyncMock()
    hearing.decoder.process = SimpleNamespace(wait=exited.wait)
    hearing.decoder.close = AsyncMock()
    messages = []

    async def notify():
        messages.append(voice_routes_message(stt=hearing, voice_route=None, tts=None))
        exited.set()

    hearing.start_listening(notify)
    await asyncio.wait_for(asyncio.gather(hearing.task, return_exceptions=True), 3)
    assert messages[0]["capture"] == "local-v1"
    assert messages[0]["hearing"]["provider"] == "Cohere Nano"
    assert "capture" not in messages[-1] and not hearing.ready
    hearing.decoder.close.assert_awaited_once()


async def test_unverified_speaker_never_decodes(hearing, monkeypatch):
    from jarvis import speaker
    from jarvis.bot.speaker_gate import GateState

    hearing.verifier = GateState(), object(), object()
    monkeypatch.setattr(speaker, "windowed_score", lambda *_: (None, None))
    await hearing.finalize(0)
    hearing.decoder.decode.assert_not_awaited()
    hearing.push_frame.assert_not_awaited()


async def test_partial_onset_after_unmute_never_decodes(hearing):
    states = [VADState.STARTING, VADState.SPEAKING, VADState.QUIET]
    await hearing.feed(SimpleNamespace(analyze_audio=AsyncMock(side_effect=states)),
                       bytes(BLOCK * len(states)), 0)
    hearing.decoder.decode.assert_not_awaited()


async def test_silence_and_hidden_leadin(hearing, monkeypatch):
    from jarvis.bot import local_hearing

    hidden = AsyncMock(return_value=True)
    monkeypatch.setattr(local_hearing, "hidden_speech", hidden)
    states = [VADState.QUIET] * 20 + [VADState.SPEAKING, VADState.QUIET]
    await hearing.feed(SimpleNamespace(analyze_audio=AsyncMock(side_effect=states)),
                       bytes(BLOCK * len(states)), 0)
    hidden.assert_awaited_once()
    hearing.decoder.decode.assert_not_awaited()


def test_worker_rejects_unisolated_or_incomplete_model(tmp_path, monkeypatch):
    import errno
    import runpy

    from jarvis.bot.local_hearing import WORKER

    verify = runpy.run_path(str(WORKER))["verify"]
    monkeypatch.setattr("socket.socket.connect_ex", lambda *_: errno.ECONNREFUSED)
    with pytest.raises(RuntimeError, match="isolation"):
        verify(tmp_path)
    monkeypatch.setattr("socket.socket.connect_ex", lambda *_: errno.EPERM)
    with pytest.raises(ValueError, match="model mismatch"):
        verify(tmp_path)
    (tmp_path / "alias").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="linked"):
        verify(tmp_path)
