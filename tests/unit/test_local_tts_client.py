"""WS-44 item E: the bot's thin client for the local speech service, against a
fake in-process HTTP server. Needs pipecat and aiohttp (both in the bot's
lock file); skips cleanly otherwise. Kokoro is never involved."""
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("pipecat")
aiohttp = pytest.importorskip("aiohttp")
from aiohttp import web  # noqa: E402

from pipecat.frames.frames import ErrorFrame, TTSAudioRawFrame  # noqa: E402

from jarvis.bot.local_tts import LocalSpeechTTSService  # noqa: E402


class FakeSpeech:
    """Stands in for services/mortimer-speech."""

    def __init__(self):
        self.requests = []
        self.chunks = [b"\x01\x00" * 100, b"\x02\x00" * 100]
        self.status = 200
        self.statuses = {}  # voice -> status override
        self.warms = []
        self.warm_status = 200
        self.disconnected = asyncio.Event()
        self.first_sent = asyncio.Event()
        self.endless = False
        self.hold = None
        self.received = asyncio.Event()

    async def warm(self, request):
        self.warms.append(await request.json())
        return web.json_response({"ok": True}, status=self.warm_status)

    async def synthesize(self, request):
        self.requests.append(await request.json())
        self.received.set()
        if self.hold is not None:
            await self.hold.wait()  # a test decides when this request answers
        status = self.statuses.get(self.requests[-1]["voice"], self.status)
        if status != 200:
            return web.json_response({"ok": False, "error": "nope"}, status=status)
        resp = web.StreamResponse(headers={"X-Sample-Rate": "24000"})
        await resp.prepare(request)
        try:
            for c in self.chunks:
                await resp.write(c)
                self.first_sent.set()
            while self.endless:
                await resp.write(b"\x03\x00" * 100)
                await asyncio.sleep(0.01)
        except (ConnectionResetError, ConnectionError, asyncio.CancelledError):
            self.disconnected.set()
            raise
        await resp.write_eof()
        return resp


@pytest.fixture
async def fake():
    f = FakeSpeech()
    app = web.Application()
    app.router.add_post("/synthesize", f.synthesize)
    app.router.add_post("/warm", f.warm)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    f.url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
    yield f
    await runner.cleanup()


def _service(url, **kw):
    svc = LocalSpeechTTSService(base_url=url, voice="bm_test", **kw)
    svc._sample_rate = 24000  # normally set by the StartFrame
    return svc


async def _collect(gen):
    return [f async for f in gen]


async def test_streams_pcm_frames_and_sends_voice(fake):
    frames = await _collect(_service(fake.url).run_tts("Hello there.", "ctx1"))
    audio = [f for f in frames if isinstance(f, TTSAudioRawFrame)]
    assert audio and not [f for f in frames if isinstance(f, ErrorFrame)]
    assert all(f.sample_rate == 24000 and f.num_channels == 1 for f in audio)
    assert all(f.context_id == "ctx1" for f in audio)
    assert sum(len(f.audio) for f in audio) == 400  # 200 samples, 2 bytes each
    assert fake.requests == [{"text": "Hello there.", "voice": "bm_test"}]


async def test_odd_chunk_boundaries_keep_samples_aligned(fake):
    fake.chunks = [b"\x01\x00\x02", b"\x00\x03\x00"]  # splits a sample in two
    frames = await _collect(_service(fake.url).run_tts("x", "c"))
    data = b"".join(f.audio for f in frames if isinstance(f, TTSAudioRawFrame))
    assert data == b"\x01\x00\x02\x00\x03\x00"
    assert all(len(f.audio) % 2 == 0 for f in frames if isinstance(f, TTSAudioRawFrame))


async def test_server_error_becomes_one_error_frame(fake):
    fake.status = 400
    frames = await _collect(_service(fake.url).run_tts("x", "c"))
    assert len(frames) == 1 and isinstance(frames[0], ErrorFrame)
    assert "400" in frames[0].error


async def test_service_down_becomes_error_frame_not_exception():
    frames = await _collect(_service("http://127.0.0.1:9").run_tts("x", "c"))
    assert len(frames) == 1 and isinstance(frames[0], ErrorFrame)
    assert "unreachable" in frames[0].error


async def test_interruption_closes_the_stream_and_the_server_sees_it(fake):
    fake.endless = True
    gen = _service(fake.url).run_tts("a long reply", "c")
    first = await gen.__anext__()
    assert isinstance(first, TTSAudioRawFrame)
    await gen.aclose()  # what pipecat's cancellation amounts to
    await asyncio.wait_for(fake.disconnected.wait(), timeout=3)


async def test_task_cancellation_stops_the_stream(fake):
    fake.endless = True

    async def consume():
        async for _ in _service(fake.url).run_tts("a long reply", "c"):
            pass

    task = asyncio.create_task(consume())
    await asyncio.wait_for(fake.first_sent.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(fake.disconnected.wait(), timeout=3)


def _designed(url):
    return _service(url, fallback_voice="bm_fb", engine_label="Designed")


async def test_primary_503_retries_with_fallback_voice(fake):
    fake.statuses = {"bm_test": 503}
    frames = await _collect(_designed(fake.url).run_tts("Hi.", "c"))
    assert [r["voice"] for r in fake.requests] == ["bm_test", "bm_fb"]
    assert all(r["text"] == "Hi." for r in fake.requests)
    assert any(isinstance(f, TTSAudioRawFrame) for f in frames)
    assert not [f for f in frames if isinstance(f, ErrorFrame)]


async def test_each_request_tries_the_primary_voice_first(fake):
    svc = _designed(fake.url)
    fake.statuses = {"bm_test": 503}
    await _collect(svc.run_tts("one", "c"))
    fake.statuses = {}
    await _collect(svc.run_tts("two", "c"))
    assert [r["voice"] for r in fake.requests] == ["bm_test", "bm_fb", "bm_test"]


async def test_both_voices_failing_yields_exactly_one_error_frame(fake):
    fake.status = 500
    frames = await _collect(_designed(fake.url).run_tts("x", "c"))
    assert len(frames) == 1 and isinstance(frames[0], ErrorFrame)
    assert "bm_test" in frames[0].error and "bm_fb" in frames[0].error
    assert len(fake.requests) == 2


async def test_connection_error_does_not_trigger_fallback():
    svc = _designed("http://127.0.0.1:9")
    frames = await _collect(svc.run_tts("x", "c"))
    assert len(frames) == 1 and isinstance(frames[0], ErrorFrame)
    assert "unreachable" in frames[0].error


async def test_no_fallback_configured_non_200_is_one_error_frame(fake):
    fake.status = 503
    frames = await _collect(_service(fake.url).run_tts("x", "c"))
    assert len(frames) == 1 and isinstance(frames[0], ErrorFrame)
    assert "503" in frames[0].error and len(fake.requests) == 1


@pytest.fixture
def bare_start(monkeypatch):
    """pipecat's own start() needs a running TaskManager; the warm-up is ours."""
    from pipecat.services.tts_service import TTSService

    async def noop(self, frame):
        return None

    monkeypatch.setattr(TTSService, "start", noop)


async def test_start_warms_only_when_a_fallback_is_set(fake, bare_start):
    from pipecat.frames.frames import StartFrame

    await _designed(fake.url).start(StartFrame())
    assert fake.warms == [{"voice": "bm_test"}]
    fake.warms.clear()
    await _service(fake.url).start(StartFrame())
    assert fake.warms == []


async def test_warm_errors_are_swallowed(fake, bare_start):
    from pipecat.frames.frames import StartFrame

    fake.warm_status = 500
    await _designed(fake.url).start(StartFrame())
    await _designed("http://127.0.0.1:9").start(StartFrame())


# --- mid-session voice change (closure plan 10.4 row 10) ---------------------

def _voice_frame(voice):
    from pipecat.frames.frames import TTSUpdateSettingsFrame
    from pipecat.services.settings import TTSSettings

    return TTSUpdateSettingsFrame(delta=TTSSettings(voice=voice))


async def _apply(svc, voice):
    """Deliver the frame the way the pipeline does: through pipecat's own
    TTSService.process_frame, not by calling our override."""
    from pipecat.processors.frame_processor import FrameDirection

    await svc.process_frame(_voice_frame(voice), FrameDirection.DOWNSTREAM)


def test_settings_store_is_complete_with_the_voice():
    """pipecat checks the store at start; the voice is its one live field."""
    from pipecat.services.settings import is_given

    svc = _service("http://127.0.0.1:9")
    assert svc._settings.voice == "bm_test"
    assert svc._settings.model is None and svc._settings.language is None
    assert all(is_given(getattr(svc._settings, n)) for n in ("model", "voice", "language"))


async def test_voice_update_frame_changes_the_voice_for_the_next_sentence(fake):
    svc = _service(fake.url, fallback_voice="bm_test")
    await _collect(svc.run_tts("one", "c"))
    await _apply(svc, "bm_other")
    assert svc._voice == "bm_other" and svc._settings.voice == "bm_other"
    await _collect(svc.run_tts("two", "c"))
    assert [(r["text"], r["voice"]) for r in fake.requests] == [
        ("one", "bm_test"), ("two", "bm_other")]


async def test_voice_update_keeps_the_fallback_voice(fake):
    svc = _service(fake.url, fallback_voice="bm_test")
    await _apply(svc, "designed:x")
    assert svc._fallback_voice == "bm_test"
    fake.statuses = {"designed:x": 503}  # the designed voice is still loading
    frames = await _collect(svc.run_tts("Hi.", "c"))
    assert [r["voice"] for r in fake.requests] == ["designed:x", "bm_test"]
    assert any(isinstance(f, TTSAudioRawFrame) for f in frames)
    assert not [f for f in frames if isinstance(f, ErrorFrame)]


async def test_voice_update_warms_a_voice_that_differs_from_the_fallback(fake):
    svc = _service(fake.url, fallback_voice="bm_test")
    await _apply(svc, "designed:x")
    assert fake.warms == [{"voice": "designed:x"}]
    fake.warms.clear()
    await _apply(svc, "bm_test")  # back to the fallback voice: nothing to load
    assert fake.warms == [] and svc._voice == "bm_test"


async def test_voice_update_with_the_service_down_still_changes_the_voice():
    svc = _service("http://127.0.0.1:9", fallback_voice="bm_test")
    await _apply(svc, "designed:x")  # the warm-up fails quietly
    assert svc._voice == "designed:x"


async def test_a_sentence_in_progress_keeps_its_voice(fake):
    """The voice is read once when a sentence starts. A change that lands
    while that sentence is being spoken applies from the next one, including
    to the sentence's own fallback decision."""
    fake.endless = True
    svc = _service(fake.url, fallback_voice="bm_test")
    gen = svc.run_tts("a long sentence", "c")
    assert isinstance(await gen.__anext__(), TTSAudioRawFrame)
    await svc._update_settings(_voice_frame("bm_other").delta)
    assert isinstance(await gen.__anext__(), TTSAudioRawFrame)
    await gen.aclose()
    assert [r["voice"] for r in fake.requests] == ["bm_test"]
    fake.endless = False
    await _collect(svc.run_tts("next", "c"))
    assert [r["voice"] for r in fake.requests] == ["bm_test", "bm_other"]


async def test_a_voice_change_mid_sentence_does_not_reach_that_sentence(fake):
    """One sentence, one voice, pinned where it can differ: the primary voice
    is still being asked for when the voice changes to the fallback voice,
    and then answers 503. The sentence was started as bm_test, so it retries
    with the fallback and is spoken. If run_tts re-read the voice it would
    see primary == fallback and give up with an error instead. The next
    sentence uses the new voice."""
    fake.hold = asyncio.Event()
    fake.statuses = {"bm_test": 503}
    svc = _service(fake.url, fallback_voice="bm_fb")
    task = asyncio.create_task(_collect(svc.run_tts("first sentence", "c")))
    await asyncio.wait_for(fake.received.wait(), timeout=3)
    assert [r["voice"] for r in fake.requests] == ["bm_test"]
    await _apply(svc, "bm_fb")  # lands while the sentence is in flight
    assert svc._voice == "bm_fb"
    fake.hold.set()
    frames = await asyncio.wait_for(task, timeout=5)
    assert [(r["text"], r["voice"]) for r in fake.requests] == [
        ("first sentence", "bm_test"), ("first sentence", "bm_fb")]
    assert any(isinstance(f, TTSAudioRawFrame) for f in frames)
    assert not [f for f in frames if isinstance(f, ErrorFrame)]
    await _collect(svc.run_tts("second sentence", "c"))
    assert (fake.requests[-1]["text"], fake.requests[-1]["voice"]) == ("second sentence", "bm_fb")
    assert len(fake.requests) == 3


def test_settings_update_is_an_ordered_frame_not_a_system_frame():
    """Why a change cannot land mid-sentence in the pipeline: pipecat 1.4
    queues TTSUpdateSettingsFrame in order with the text frames (a control
    frame), and run_tts is awaited inside the text frame's processing."""
    from pipecat.frames.frames import ControlFrame, SystemFrame, TTSUpdateSettingsFrame

    assert issubclass(TTSUpdateSettingsFrame, ControlFrame)
    assert not issubclass(TTSUpdateSettingsFrame, SystemFrame)


async def test_kokoro_shaped_client_does_not_warm_at_start(fake, bare_start):
    """Primary voice equal to the fallback (how the kokoro provider builds
    it): nothing to load, so start() posts no /warm."""
    from pipecat.frames.frames import StartFrame

    await _service(fake.url, fallback_voice="bm_test").start(StartFrame())
    assert fake.warms == []


# --- the voice line under the orb (Larry, 2026-12-24) ---------------------


async def test_the_app_is_told_when_the_heard_voice_changes(fake):
    svc = _designed(fake.url)
    told = []

    async def heard():
        told.append(svc._stand_in)

    svc.on_voice_heard = heard
    await _collect(svc.run_tts("one", "c"))
    assert told == []  # the chosen voice, as already shown
    fake.statuses = {"bm_test": 503}
    await _collect(svc.run_tts("two", "c"))
    await _collect(svc.run_tts("three", "c"))
    assert told == ["bm_fb"]  # once, not per sentence
    fake.statuses = {}
    await _collect(svc.run_tts("four", "c"))
    assert told == ["bm_fb", None]
    await _apply(svc, "bm_other")
    assert told == ["bm_fb", None, None]


async def test_a_voice_that_gave_no_audio_is_never_named(fake):
    svc = _designed(fake.url)
    svc.on_voice_heard = lambda: pytest.fail("nothing was heard")
    fake.status = 500
    await _collect(svc.run_tts("x", "c"))
    assert svc._stand_in is None


async def test_a_failing_voice_line_does_not_stop_speech(fake):
    svc = _designed(fake.url)

    async def broken():
        raise RuntimeError("transport gone")

    svc.on_voice_heard = broken
    fake.statuses = {"bm_test": 503}
    frames = await _collect(svc.run_tts("Hi.", "c"))
    assert any(isinstance(f, TTSAudioRawFrame) for f in frames)
    assert not [f for f in frames if isinstance(f, ErrorFrame)]
