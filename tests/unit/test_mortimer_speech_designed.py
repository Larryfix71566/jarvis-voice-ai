"""Designed-voice engine and HTTP behaviour of services/mortimer-speech.
No mlx: the model and reference loaders are injected fakes."""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import time
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")
np = pytest.importorskip("numpy")
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

PATH = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech" / "mortimer_speech.py"
spec = importlib.util.spec_from_file_location("mortimer_speech_designed_under_test", PATH)
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)


def make_voice_dir(base: Path, name="jarvis", **over) -> Path:
    d = base / name
    d.mkdir(parents=True)
    ref = d / "reference.wav"
    ref.write_bytes(b"RIFFfake")
    meta = {"voice": f"designed:{name}", "model": "fake/model", "ref_audio": "reference.wav",
            "ref_text": "hello there", "lang_code": "english", "description": "calm",
            "designed_with": ms.VOICE_DESIGN_MODEL,
            "reference_sha256": hashlib.sha256(b"RIFFfake").hexdigest()}
    meta.update(over)
    (d / "voice.json").write_text(json.dumps(meta))
    return d


class Res:
    def __init__(self, audio, rate=24000):
        self.audio = np.array(audio, dtype=np.float32)
        self.sample_rate = rate


class FakeModel:
    def __init__(self, chunks=None, fail_after=None, delay=0.0, n=None):
        self.chunks = chunks if chunks is not None else [Res([0.0, 0.5, -0.5])]
        self.fail_after = fail_after
        self.delay = delay
        self.n = n
        self.calls = []
        self.pulled = 0

    def generate(self, **kw):
        self.calls.append(kw)
        if self.n is not None:
            for _ in range(self.n):
                self.pulled += 1
                time.sleep(self.delay)
                yield Res([0.1] * 100)
            return
        for i, c in enumerate(self.chunks):
            if self.fail_after is not None and i == self.fail_after:
                raise RuntimeError("generate exploded")
            self.pulled += 1
            yield c


def make_engine(tmp_path, model=None, fail_loads=0, names=("jarvis",)):
    for n in names:
        make_voice_dir(tmp_path, n)
    voices = ms.discover_designed_voices(tmp_path)
    model = model or FakeModel()
    stats = {"model_loads": 0, "ref_loads": 0, "fail": fail_loads}

    def load_model(repo):
        stats["model_loads"] += 1
        if stats["fail"] > 0:
            stats["fail"] -= 1
            raise RuntimeError("no weights")
        return model

    def load_ref(path):
        stats["ref_loads"] += 1
        return f"ref:{path}"

    eng = ms.DesignedVoiceEngine(voices, load_model=load_model, load_reference=load_ref)
    return eng, model, stats


async def wait_state(eng, voice, want, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        st = eng.states()[voice]
        if st == want or (want == "failed" and st.startswith("failed")):
            return st
        await asyncio.sleep(0.01)
    raise AssertionError(f"state {eng.states()[voice]!r}, wanted {want}")


async def collect(agen):
    return [c async for c in agen]


# ---------------------------------------------------------------- discovery

def test_discovery_valid(tmp_path):
    make_voice_dir(tmp_path)
    found = ms.discover_designed_voices(tmp_path)
    v = found["designed:jarvis"]
    assert v.ref_text == "hello there" and v.model == "fake/model"
    assert v.ref_audio == tmp_path / "jarvis" / "reference.wav"


def test_discovery_missing_dir_is_empty(tmp_path):
    assert ms.discover_designed_voices(tmp_path / "nope") == {}


@pytest.mark.parametrize("over", [
    {"voice": "jarvis"},
    {"voice": "designed:other"},
    {"ref_audio": "../reference.wav"},
    {"ref_audio": "sub/reference.wav"},
    {"ref_audio": "/etc/passwd"},
    {"ref_audio": "missing.wav"},
    {"reference_sha256": "0" * 64},
    {"ref_text": ""},
    {"ref_text": "   "},
    {"ref_text": 5},
])
def test_discovery_skips_invalid_and_never_raises(tmp_path, over, caplog):
    make_voice_dir(tmp_path, **over)
    assert ms.discover_designed_voices(tmp_path) == {}
    assert "jarvis" in caplog.text


def test_discovery_survives_garbage_json(tmp_path):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "voice.json").write_text("{not json")
    (tmp_path / "file.txt").write_text("x")
    make_voice_dir(tmp_path, "good")
    assert list(ms.discover_designed_voices(tmp_path)) == ["designed:good"]


# ------------------------------------------------------------------ engine

async def test_state_machine_and_stream_before_ready(tmp_path):
    eng, model, _ = make_engine(tmp_path)
    try:
        assert eng.states() == {"designed:jarvis": "cold"}
        with pytest.raises(ms.VoiceNotReady) as ei:
            await collect(eng.stream("hi", "designed:jarvis", 1.0))
        assert ei.value.state == "loading"  # starting the load is a side effect
        await wait_state(eng, "designed:jarvis", "ready")
        assert eng.warm("designed:jarvis") == "ready"
    finally:
        eng.shutdown()


async def test_failed_load_then_retry(tmp_path):
    eng, _, stats = make_engine(tmp_path, fail_loads=1)
    try:
        assert eng.warm("designed:jarvis") == "loading"
        st = await wait_state(eng, "designed:jarvis", "failed")
        assert "no weights" in st
        assert eng.warm("designed:jarvis") == "loading"
        await wait_state(eng, "designed:jarvis", "ready")
        assert stats["model_loads"] == 2
    finally:
        eng.shutdown()


async def test_generate_kwargs_and_reference_loaded_once(tmp_path):
    eng, model, stats = make_engine(tmp_path)
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        await collect(eng.stream("one", "designed:jarvis", 1.0))
        await collect(eng.stream("two", "designed:jarvis", 1.3))
        assert stats["ref_loads"] == 1 and stats["model_loads"] == 1
        kw = model.calls[0]
        assert kw["text"] == "one" and kw["ref_text"] == "hello there"
        assert kw["lang_code"] == "english" and kw["stream"] is True
        assert kw["streaming_interval"] == 0.32
        assert kw["ref_audio"].startswith("ref:") and "voice" not in kw and "speed" not in kw
    finally:
        eng.shutdown()


async def test_shared_model_loaded_once_for_two_voices(tmp_path):
    eng, _, stats = make_engine(tmp_path, names=("a", "b"))
    try:
        eng.warm("designed:a")
        eng.warm("designed:b")
        await wait_state(eng, "designed:a", "ready")
        await wait_state(eng, "designed:b", "ready")
        assert stats["model_loads"] == 1 and stats["ref_loads"] == 2
    finally:
        eng.shutdown()


async def test_float_to_int16_and_clipping(tmp_path):
    model = FakeModel(chunks=[Res([0.0, 0.5, -0.5, 2.0, -3.0])])
    eng, _, _ = make_engine(tmp_path, model=model)
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        (chunk,) = await collect(eng.stream("x", "designed:jarvis", 1.0))
        got = np.frombuffer(chunk, dtype=np.int16).tolist()
        assert got == [0, 16383, -16383, 32767, -32767]
    finally:
        eng.shutdown()


async def test_wrong_sample_rate_surfaces(tmp_path):
    eng, _, _ = make_engine(tmp_path, model=FakeModel(chunks=[Res([0.1], rate=16000)]))
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        with pytest.raises(RuntimeError, match="16000"):
            await collect(eng.stream("x", "designed:jarvis", 1.0))
    finally:
        eng.shutdown()


async def test_producer_exception_surfaces_after_good_chunks(tmp_path):
    model = FakeModel(chunks=[Res([0.1]), Res([0.2]), Res([0.3])], fail_after=1)
    eng, _, _ = make_engine(tmp_path, model=model)
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        got = []
        with pytest.raises(RuntimeError, match="exploded"):
            async for c in eng.stream("x", "designed:jarvis", 1.0):
                got.append(c)
        assert len(got) == 1
    finally:
        eng.shutdown()


async def test_early_close_stops_the_producer(tmp_path):
    model = FakeModel(n=1000, delay=0.005)
    eng, _, _ = make_engine(tmp_path, model=model)
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        gen = eng.stream("x", "designed:jarvis", 1.0)
        await gen.__anext__()
        await gen.aclose()
        # the executor has one thread: this returns once the producer is done
        await asyncio.get_running_loop().run_in_executor(eng._executor, lambda: None)
        assert model.pulled < 100
        # and the engine is still usable afterwards
        model.n = None
        assert len(await collect(eng.stream("y", "designed:jarvis", 1.0))) == 1
    finally:
        eng.shutdown()


# ---------------------------------------------------------------- combined

class FakeKokoro:
    name = "fake-kokoro"

    def __init__(self):
        self.calls = []

    def voices(self):
        return ["bm_a", "bf_b"]

    async def stream(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        yield b"\x01\x00" * 4


async def test_combined_dispatch_and_voices(tmp_path):
    eng, _, _ = make_engine(tmp_path, names=("zed", "ace"))
    k = FakeKokoro()
    comb = ms.CombinedEngine(k, eng)
    try:
        assert comb.name == "fake-kokoro+qwen3-tts"
        assert comb.voices() == ["bm_a", "bf_b", "designed:ace", "designed:zed"]
        assert await collect(comb.stream("hi", "bm_a", 1.0)) == [b"\x01\x00" * 4]
        assert k.calls == [("hi", "bm_a", 1.0)]
        assert comb.warm("bm_a") == "ready"
        assert comb.warm("designed:ace") == "loading"
        assert set(comb.designed_states()) == {"designed:ace", "designed:zed"}
        with pytest.raises(ms.VoiceNotReady):
            await collect(comb.stream("hi", "designed:zed", 1.0))
    finally:
        comb.shutdown()


# -------------------------------------------------------------------- HTTP

async def _client(engine):
    c = TestClient(TestServer(ms.make_app(engine)))
    await c.start_server()
    return c


async def test_http_503_warm_and_health(tmp_path):
    eng, _, _ = make_engine(tmp_path)
    comb = ms.CombinedEngine(FakeKokoro(), eng)
    c = await _client(comb)
    try:
        h = await (await c.get("/health")).json()
        assert h["designed"] == {"designed:jarvis": "cold"}
        r = await c.post("/synthesize", json={"text": "hi", "voice": "designed:jarvis"})
        assert r.status == 503
        body = await r.json()
        assert body["state"] == "loading" and "not ready" in body["error"]
        await wait_state(eng, "designed:jarvis", "ready")
        r = await c.post("/synthesize", json={"text": "hi", "voice": "designed:jarvis"})
        assert r.status == 200 and len(await r.read()) == 6
        r = await c.post("/warm", json={"voice": "designed:jarvis"})
        assert (await r.json()) == {"ok": True, "voice": "designed:jarvis", "state": "ready"}
        r = await c.post("/warm", json={"voice": "bm_a"})
        assert (await r.json())["state"] == "ready"
        # Kokoro voices still synthesize through the combined engine
        r = await c.post("/synthesize", json={"text": "hi", "voice": "bm_a"})
        assert r.status == 200
    finally:
        await c.close()
        comb.shutdown()


# An empty model result on the plain designed voice (no output effect) used to
# reach the HTTP layer as a zero-length chunk: 200 with no audio, which the bot
# cannot tell from success, so nothing was spoken and no fallback ran.

EMPTY_RESULTS = [[Res([])], [Res([]), Res([])]]
EMPTY_IDS = ["one-empty-result", "only-empty-results"]


@pytest.mark.parametrize("chunks", EMPTY_RESULTS, ids=EMPTY_IDS)
async def test_empty_results_yield_no_chunk(tmp_path, chunks):
    eng, model, _ = make_engine(tmp_path, model=FakeModel(chunks=chunks))
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        assert await collect(eng.stream("x", "designed:jarvis", 1.0)) == []
        assert model.pulled == len(chunks)
    finally:
        eng.shutdown()


@pytest.mark.parametrize("chunks", EMPTY_RESULTS, ids=EMPTY_IDS)
async def test_http_empty_results_refuse_instead_of_silent_200(tmp_path, chunks):
    eng, _, _ = make_engine(tmp_path, model=FakeModel(chunks=chunks))
    comb = ms.CombinedEngine(FakeKokoro(), eng)
    c = await _client(comb)
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        r = await c.post("/synthesize", json={"text": "hi", "voice": "designed:jarvis"})
        assert r.status == 500
        assert "no audio" in (await r.json())["error"]
        # the fallback voice the bot asks for next still answers
        r = await c.post("/synthesize", json={"text": "hi", "voice": "bm_a"})
        assert r.status == 200 and await r.read() == b"\x01\x00" * 4
    finally:
        await c.close()
        comb.shutdown()


async def test_http_empty_results_around_audio_send_only_the_audio(tmp_path):
    model = FakeModel(chunks=[Res([]), Res([0.0, 0.5, -0.5]), Res([])])
    eng, _, _ = make_engine(tmp_path, model=model)
    c = await _client(ms.CombinedEngine(FakeKokoro(), eng))
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        r = await c.post("/synthesize", json={"text": "hi", "voice": "designed:jarvis"})
        assert r.status == 200
        assert np.frombuffer(await r.read(), dtype=np.int16).tolist() == [0, 16383, -16383]
    finally:
        await c.close()
        eng.shutdown()


async def test_bot_client_falls_back_when_the_designed_voice_is_empty(tmp_path):
    """Across the real boundary: the bot's own client against this service."""
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import ErrorFrame, TTSAudioRawFrame

    from jarvis.bot.local_tts import LocalSpeechTTSService

    eng, _, _ = make_engine(tmp_path, model=FakeModel(chunks=[Res([])]))
    kokoro = FakeKokoro()
    c = await _client(ms.CombinedEngine(kokoro, eng))
    try:
        eng.warm("designed:jarvis")
        await wait_state(eng, "designed:jarvis", "ready")
        svc = LocalSpeechTTSService(base_url=str(c.make_url("")), voice="designed:jarvis",
                                    fallback_voice="bm_a", engine_label="Designed")
        svc._sample_rate = 24000  # normally set by the StartFrame
        frames = [f async for f in svc.run_tts("Hello.", "ctx")]
        audio = b"".join(f.audio for f in frames if isinstance(f, TTSAudioRawFrame))
        assert audio == b"\x01\x00" * 4            # the Kokoro fallback spoke
        assert [call[1] for call in kokoro.calls] == ["bm_a"]
        assert not [f for f in frames if isinstance(f, ErrorFrame)]
    finally:
        await c.close()
        eng.shutdown()


@pytest.mark.parametrize("body", [{"voice": "nope"}, {}, {"voice": ""}, ["x"]])
async def test_warm_bad_requests_400(body):
    c = await _client(FakeKokoro())
    try:
        assert (await c.post("/warm", json=body)).status == 400
        assert (await c.post("/warm", data=b"{bad")).status == 400
    finally:
        await c.close()


async def test_warm_on_plain_engine_and_plain_health_unchanged():
    c = await _client(FakeKokoro())
    try:
        r = await c.post("/warm", json={"voice": "bm_a"})
        assert (await r.json()) == {"ok": True, "voice": "bm_a", "state": "ready"}
        assert (await (await c.get("/health")).json()) == {
            "ok": True, "engine": "fake-kokoro", "sample_rate": 24000}
    finally:
        await c.close()


async def test_health_omits_designed_when_empty():
    class Empty(FakeKokoro):
        def designed_states(self):
            return {}

    c = await _client(Empty())
    try:
        assert "designed" not in await (await c.get("/health")).json()
    finally:
        await c.close()
