"""WS-44 voice tab, Jarvis: tuning a designed voice through #570's routes.

The Jarvis controls, the fake pitch helper (a script speaking the real pipe
protocol), the fake denoiser and the "original chain" reference are ported
from PR #571 (branch claude/ws44-voice-tuning-20261222), adapted to the
GET /tuning, PUT /tuning/{voice} and POST /synthesize {tune, preview} surface.

Faked: the Qwen3-TTS model, the denoiser, Kokoro and the pitch helper. Real:
the service's code from the HTTP request to the PCM bytes, including
full_isolation.PreparedIsolation and IsolationStream. The Swift helper, MLX and
the ONNX denoiser are NOT exercised here.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import math
import sys
import threading
import time
import types
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("aiohttp")
pytest.importorskip("scipy")
from aiohttp import ClientTimeout  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from scipy.signal import firwin, lfilter  # noqa: E402

SERVICE = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"
if str(SERVICE) not in sys.path:
    sys.path.insert(0, str(SERVICE))  # full_isolation is imported by name
spec = importlib.util.spec_from_file_location("mortimer_speech_jarvis_tests", SERVICE / "mortimer_speech.py")
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)
tn = ms.tuning
import full_isolation as fi  # noqa: E402

ISO = "designed:iso"
PLAIN = "designed:plain"
RATE = 24000


def speechlike(n=20000, level=0.3):
    t = np.arange(n) / RATE
    tones = sum(np.sin(2 * np.pi * f * t) for f in (150, 230, 370, 900, 2800, 5200))
    return (level * tones / 6).astype(np.float32)


# ----------------------------------------------------------------- the fakes

# The accounting full_isolation_pitch.swift implements, with linear resampling
# in place of Core Audio: it proves counts and timing, not sound quality.
# cents and overlap nudge the level so their effect is visible in the output.
HELPER = '''#!{python} -IS
import array, json, os, sys
OLD = {old}
args = sys.argv[1:]
with open(os.path.abspath(__file__) + ".log", "a") as fh:
    fh.write(json.dumps(args) + "\\n")
opt = dict(zip(args[::2], args[1::2])) if not OLD else dict()
if args == ["--capabilities"] and not OLD:
    print("tune-1"); sys.exit(0)
m = int(opt.get("--rate-milli", 1000))
gain = 1 + (int(opt.get("--cents", 100)) - 100) / 1000 + (int(opt.get("--overlap", 16)) - 16) / 1000
P, L, B = 12000, 4800, 7680
floor = lambda x: x * 1000 // m
tail, first = max(L, -(-L * 1000 // m)), floor(P)
zeros = lambda n: array.array("f", bytes(4 * n))
def read(n):
    data = sys.stdin.buffer.read(n)
    if len(data) < n:
        if data: sys.exit(1)
        return None
    return data
buf, offered, done = zeros(P), P, floor(P - L)
def at(k):
    i, part = divmod(k * m, 1000)
    return buf[i] if not part else buf[i] + (buf[i + 1] - buf[i]) * part / 1000
def send(end):
    global done
    ks = range(max(done, first), max(end, first))
    if len(ks) and ks[-1] * m > (len(buf) - 1) * 1000: sys.exit(1)   # read past the input
    out = buf[ks.start:ks.stop] if m == 1000 else array.array("f", map(at, ks))
    if gain != 1: out = array.array("f", (x * gain for x in out))
    done = max(done, end)
    sys.stdout.buffer.write(len(out).to_bytes(4, "little") + out.tobytes()); sys.stdout.buffer.flush()
while (head := read(4)) is not None:
    n = int.from_bytes(head, "little")
    if n == 0:
        buf.extend(zeros(P + L)); send(floor(offered) + tail); break
    if n > B: sys.exit(1)
    buf.frombytes(read(4 * n)); offered += n
    send(floor(offered - L))
'''


def write_helper(folder: Path, old=False) -> Path:
    path = folder / ("old-helper" if old else "helper")
    path.write_text(HELPER.format(python=sys.executable, old=old))
    path.chmod(0o755)
    return path


def helper_runs(path: Path) -> list:
    return [json.loads(line) for line in Path(f"{path}.log").read_text().splitlines()]


class Denoised:
    def __init__(self, samples):
        self.sample_rate = 48000
        self.samples = np.asarray(samples, dtype=np.float32)


class FakeDenoiser:
    """24 kHz in, 48 kHz out, with an odd-length tail like a real block codec."""
    sample_rate = 48000

    def __init__(self, *_):
        pass

    def reset(self):
        pass

    def run(self, samples, rate):
        assert rate == RATE
        return Denoised(np.repeat(samples, 2)[1 if len(samples) % 2 else 0:])

    def flush(self):
        return Denoised(np.zeros(961))


class FakeModel:
    """Unseeded, each take differs; a seed reaches it only on its own thread."""

    def __init__(self):
        self.calls = []
        self.chunks = 3
        self.delay = 0.0
        self.gate = None
        self.entered = threading.Event()
        self.random = threading.local()
        self.refuses = None   # a generate() argument this model chokes on
        self.generate_config = {"temperature": 0.9, "top_k": 50, "top_p": 1.0,
                                "repetition_penalty": 1.05}

    # mlx-audio 0.6.9's Qwen3TTS has this method; tuning.model_defaults reads it.
    def _resolve_generation_options(self, temperature, max_tokens, top_k, top_p, repetition_penalty):
        cfg = self.generate_config
        return {"temperature": cfg["temperature"], "max_tokens": 2048, "top_k": cfg["top_k"],
                "top_p": cfg["top_p"], "repetition_penalty": cfg["repetition_penalty"]}

    def seed(self, value):
        self.random.rng = np.random.default_rng(value)

    def generate(self, **kw):
        self.calls.append(kw)
        if self.refuses is not None and self.refuses in kw:
            raise ValueError(f"cannot do {self.refuses}")
        return self._chunks(kw)

    def _chunks(self, kw):
        rng = getattr(self.random, "rng", None) or np.random.default_rng()
        heat = kw.get("temperature", 0.9)
        for _ in range(self.chunks):
            self.entered.set()
            if self.gate is not None:
                self.gate.wait(timeout=5)
            time.sleep(self.delay)
            noise = rng.normal(0, 0.01 * heat, 7680).astype(np.float32)
            yield types.SimpleNamespace(sample_rate=RATE, audio=speechlike(7680) + noise)


class Daniel:
    """Kokoro stand-in, as in test_full_isolation.py."""
    name = "fake-kokoro"

    def __init__(self):
        self.calls = []

    def voices(self):
        return ["bm_daniel"]

    async def stream(self, *args):
        self.calls.append(args)
        yield b"\x05\x00"


def make_isolation(tmp_path, monkeypatch, old=False):
    """The real PreparedIsolation over a fake denoiser and a fake helper."""
    home = tmp_path / "effect"
    home.mkdir(exist_ok=True)
    (home / fi.MODEL_FILE).write_bytes(b"fake weights")
    monkeypatch.setattr(fi, "MODEL_SHA256", hashlib.sha256(b"fake weights").hexdigest())
    sherpa = types.SimpleNamespace(
        OfflineSpeechDenoiserModelConfig=lambda **_: None,
        OfflineSpeechDenoiserDpdfNetModelConfig=lambda **_: None,
        OnlineSpeechDenoiserConfig=lambda *_: None, OnlineSpeechDenoiser=FakeDenoiser)
    monkeypatch.setitem(sys.modules, "sherpa_onnx", sherpa)
    helper = write_helper(tmp_path, old)
    return fi.PreparedIsolation(home, helper, stop=threading.Event()), helper


def render(isolation, audio, params=None, chunk=7000) -> bytes:
    stop = threading.Event()
    stream = isolation.stream(stop, params) if params is not None else isolation.stream(stop)
    with stream as effect:
        out = [p for i in range(0, len(audio), chunk) for p in effect.feed(audio[i:i + chunk])]
        return b"".join(out + list(effect.finish()))


async def until(ready, timeout=5):
    end = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.005)


class Rig:
    """The service with a fake Kokoro, a plain designed voice and an isolation voice."""

    def __init__(self, tmp_path, monkeypatch, old_helper=False):
        self.model = FakeModel()
        self.isolation, self.helper = make_isolation(tmp_path, monkeypatch, old_helper)
        self.seeds = []
        self.store = tn.TuningStore(tmp_path / "models" / "tuning.json")
        voices = {
            name: ms.DesignedVoice(voice=name, model="fake/model", ref_audio=Path("r.wav"),
                                   ref_text="hello", lang_code="english", description="",
                                   output_effect=effect)
            for name, effect in ((ISO, ms.FULL_ISOLATION), (PLAIN, None))}

        def seed(value):
            self.seeds.append((value, threading.current_thread().name))
            self.model.seed(value)

        self.designed = ms.DesignedVoiceEngine(
            voices, load_model=lambda _: self.model, load_reference=lambda _: "ref",
            load_isolation=lambda _: self.isolation, seed=seed)
        self.daniel = Daniel()
        self.engine = ms.CombinedEngine(self.daniel, self.designed)

    async def start(self):
        for voice in (ISO, PLAIN):
            self.designed.warm(voice)
        await until(lambda: set(self.designed.states().values()) == {"ready"})
        server = TestServer(ms.make_app(self.engine, tuning_store=self.store))
        await server.start_server(shutdown_timeout=1)
        self.client = TestClient(server, timeout=ClientTimeout(total=8))
        await self.client.start_server()

    async def stop(self):
        if self.model.gate is not None:
            self.model.gate.set()
        await self.client.close()
        self.engine.shutdown()

    async def say(self, voice, **extra):
        resp = await self.client.post("/synthesize", json={"voice": voice, "text": "Hello.", **extra})
        assert resp.status == 200, await resp.text()
        return await resp.read()

    async def preview(self, voice, tune=None, text="Hello."):
        resp = await self.client.post("/synthesize", json={
            "voice": voice, "text": text, "tune": tune or {}, "preview": True})
        assert resp.status == 200, await resp.text()
        return await resp.read()

    async def save(self, voice, settings):
        resp = await self.client.put(f"/tuning/{voice}", json=settings)
        return resp.status, await resp.json()

    async def row(self, voice):
        body = await (await self.client.get("/tuning")).json()
        return next(r for r in body["voices"] if r["voice"] == voice), body


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    await r.start()
    yield r
    await r.stop()


# ------------------------------------------------- nothing saved, nothing moved

def original_peaking(frequency, q, db):
    """Copied from full_isolation.py as it was before tuning (c7436a35)."""
    gain = 10 ** (db / 40)
    omega = 2 * math.pi * frequency / 24000
    alpha = math.sin(omega) / (2 * q)
    mid = -2 * math.cos(omega)
    return (1 + alpha * gain, mid, 1 - alpha * gain), (1 + alpha / gain, mid, 1 - alpha / gain)


ORIGINAL_BANDS = [(225, 0.85, 1.9), (360, 0.85, -1.5), (2850, 0.9, 1.8), (5300, 1.1, 0.65)]


def original_render(audio, chunk=7000) -> bytes:
    """The whole original chain in one piece, for the fakes used here."""
    class Run:
        def __init__(self, b, a):
            self.b, self.a, self.z = b, a, np.zeros(max(len(a), len(b)) - 1)

        def __call__(self, x):
            y, self.z = lfilter(self.b, self.a, x, zi=self.z)
            return y

    rich, *clarity = [Run(*original_peaking(*band)) for band in ORIGINAL_BANDS]
    decimate = Run(firwin(63, 0.46), (1.0,))
    denoiser, phase, piped = FakeDenoiser(), 0, []
    blocks = [part[i:i + 7680] for s in range(0, len(audio), chunk)
              for part in (audio[s:s + chunk],) for i in range(0, len(part), 7680)]
    for block in [*blocks, None]:
        got = (denoiser.flush() if block is None else denoiser.run(rich(block), 24000)).samples
        piped.append(decimate(got)[phase::2])
        phase = (phase + len(got)) % 2
    # At normal pace the helper returns its input, then its fixed 4800 tail.
    out = np.concatenate([*piped, np.zeros(4800)]).astype("<f4")
    for band in clarity:
        out = band(out)
    return (np.clip(out, -1, 1) * 32767).astype("<i2").tobytes()


def all_defaults(kind, model_defaults=None):
    """What the app sends with every slider where it started."""
    md = model_defaults or {"expressiveness": 0.9, "top_k": 50, "top_p": 1.0,
                            "repetition_penalty": 1.5}
    keys = tn.designed_knobs(kind, helper_can_tune=True, model_defaults=md)
    return {k: tn.designed_default(k, md) for k in keys} | {"blend": []}, md


def test_default_effect_is_bit_identical_and_runs_the_original_command(tmp_path, monkeypatch):
    isolation, helper = make_isolation(tmp_path, monkeypatch)
    audio = speechlike(30001, 1.4)  # loud enough that the original clipping shows
    want = original_render(audio)
    assert np.abs(np.frombuffer(want, "<i2")).max() == 32767
    assert render(isolation, audio) == want
    # one proof at load, one capability question, one render: no arguments
    assert helper_runs(helper) == [[], ["--capabilities"], []]


def test_default_filters_are_the_original_coefficients():
    stream = fi.IsolationStream(None, None, None)
    assert [(f._b, f._a) for f in [stream._richness, *stream._clarity]] == [
        original_peaking(*band) for band in ORIGINAL_BANDS]
    assert list(fi.DEFAULT_BANDS) == ORIGINAL_BANDS
    # The table's band defaults are the same numbers.
    for (hz, q, db), band in zip(ORIGINAL_BANDS, tn.BAND_NAMES):
        assert [tn.DESIGNED_KNOBS[f"{band}_{p}"][4] for p in ("hz", "q", "db")] == [hz, q, db]


@pytest.mark.parametrize("kind", [tn.ISOLATION, tn.DESIGNED])
def test_every_slider_at_its_start_means_nothing_to_store_or_apply(kind):
    entry, md = all_defaults(kind)
    assert tn.designed_settings(kind, entry, md) == {}
    assert tn.isolation_params({}) is None
    assert tn.generate_args({}) == {}
    assert tn.helper_args({}) == ((), 1000)
    for key in tn.designed_knobs(kind, helper_can_tune=True, model_defaults=md):
        lo, hi = tn.DESIGNED_KNOBS[key][1:3]
        for edge in (lo, hi):   # both ends are on the slider's own grid
            got = tn.designed_settings(kind, {key: edge}, md)
            assert got in ({key: edge}, {}), key


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_pcm_without_level_settings_is_the_original_formula(dtype):
    audio = np.array([0, 0.5, -0.5, 0.9, -0.95, 2, -3], dtype=dtype)
    want = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    assert tn.designed_pcm(audio, {}) == want
    assert tn.designed_pcm(audio, {"pitch_cents": 300, "speed": 1.1, "expressiveness": 0.6}) == want
    assert tn.designed_pcm(audio, {"presence_db": 2.0}) != want


async def test_untuned_speech_calls_the_model_and_engines_exactly_as_before(rig):
    for voice in (ISO, PLAIN):
        await rig.say(voice)
        # The app's own preview-less request with every slider at its start too.
        entry, _ = all_defaults(tn.designed_kind(ms.FULL_ISOLATION if voice == ISO else None),
                                rig.designed.designed_info(voice)["model_defaults"])
        await rig.say(voice, tune=entry)
    base = {"text": "Hello.", "ref_audio": "ref", "ref_text": "hello", "lang_code": "english",
            "stream": True, "streaming_interval": 0.32}
    assert rig.model.calls == [base] * 4
    assert rig.seeds == []  # live speech is never seeded
    assert all(run == [] for run in helper_runs(rig.helper)[2:])
    assert not rig.store.path.exists()


async def test_isolation_voice_output_matches_the_original_chain(rig):
    """End to end over HTTP: nothing saved gives the original chain's bytes."""
    rig.model._chunks = lambda kw: iter(
        [types.SimpleNamespace(sample_rate=RATE, audio=speechlike(7680, 0.6)) for _ in range(3)])
    got = await rig.say(ISO)
    want = original_render(np.concatenate([speechlike(7680, 0.6)] * 3), chunk=7680)
    assert got == want


# ------------------------------------------------------- each setting does something

ISOLATION_CHANGES = {
    "pitch_cents": 200, "speed": 1.1, "overlap": 8, "gain_db": -6.0,
    "body_db": 4.0, "mud_db": 2.0, "presence_db": -3.0, "air_db": 3.0,
    "body_hz": 150.0, "mud_hz": 500.0, "presence_hz": 4000.0, "air_hz": 8000.0,
    "body_q": 2.0, "mud_q": 2.0, "presence_q": 2.0, "air_q": 2.5,
}


def test_the_change_list_covers_every_effect_and_output_knob():
    assert set(ISOLATION_CHANGES) == {
        k for k, v in tn.DESIGNED_KNOBS.items() if tn.ISOLATION in v[7] and v[8] != "model"}


async def test_effect_settings_change_the_sound_and_a_preview_is_repeatable(rig):
    base = await rig.preview(ISO)
    assert await rig.preview(ISO) == base   # seeded: the same take again
    for key, value in ISOLATION_CHANGES.items():
        assert await rig.preview(ISO, {key: value}) != base, key
    assert await rig.preview(ISO, {"blend": []}) == base


@pytest.mark.parametrize("key,arg,value", [
    ("expressiveness", "temperature", 0.6), ("top_p", "top_p", 0.8),
    ("top_k", "top_k", 20), ("repetition_penalty", "repetition_penalty", 1.8)])
async def test_model_settings_reach_generate(rig, key, arg, value):
    await rig.preview(PLAIN)
    await rig.preview(PLAIN, {key: value})
    base, tuned = rig.model.calls
    assert tuned == base | {arg: value}
    assert type(tuned[arg]) is type(value)


async def test_top_k_is_a_whole_number_even_when_the_app_sends_a_float(rig):
    await rig.preview(PLAIN, {"top_k": 20.0})
    assert type(rig.model.calls[0]["top_k"]) is int  # mlx refuses 20.0


async def test_a_model_knob_at_the_models_own_default_is_not_passed(rig):
    await rig.preview(PLAIN, {"expressiveness": 0.9, "repetition_penalty": 1.5, "top_k": 50})
    assert set(rig.model.calls[0]) == {"text", "ref_audio", "ref_text", "lang_code",
                                       "stream", "streaming_interval"}


async def test_plain_designed_voice_has_volume_and_sampling_only(rig):
    row, _ = await rig.row(PLAIN)
    assert row["tunable"] and row["knobs"] == [
        "expressiveness", "gain_db", "top_p", "top_k", "repetition_penalty"]
    resp = await rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Hi.", "tune": {"pitch_cents": 200}})
    assert resp.status == 400 and "unknown setting" in (await resp.json())["error"]
    base = await rig.preview(PLAIN)
    quiet = await rig.preview(PLAIN, {"gain_db": -6.0})
    ratio = np.abs(np.frombuffer(quiet, "<i2")).max() / np.abs(np.frombuffer(base, "<i2")).max()
    assert ratio == pytest.approx(10 ** (-6 / 20), abs=0.002)


def test_everything_at_maximum_stays_in_range(tmp_path, monkeypatch):
    isolation, _ = make_isolation(tmp_path, monkeypatch)
    loud = {f"{band}_db": 6.0 for band in tn.BAND_NAMES} | {"gain_db": 6.0}
    pcm = np.frombuffer(render(isolation, speechlike(30000, 6.0), tn.isolation_params(loud)), "<i2")
    assert 30000 < np.abs(pcm.astype(int)).max() <= 32767


# ------------------------------------------------------------------ pitch helper

@pytest.mark.parametrize("pace", [0.8, 0.9, 1.0, 1.1, 1.25])
@pytest.mark.parametrize("frames", [1, 7680, 7681, 60007])
def test_framing_holds_at_every_pace(tmp_path, pace, frames):
    helper = write_helper(tmp_path)
    settings = tn.designed_settings(tn.ISOLATION, {"speed": pace, "pitch_cents": 0})
    args, rate = tn.helper_args(settings)
    assert rate == round(pace * 1000)
    audio = speechlike(frames)
    with fi.PitchPipe(helper, threading.Event(), args, rate) as pipe:
        replies = [len(pipe.exchange(audio[i:i + fi.BLOCK])) for i in range(0, frames, fi.BLOCK)]
        replies.append(len(pipe.exchange(())))
    tail = max(4800, math.ceil(4800 * 1000 / rate))
    assert abs(sum(replies) - tail - frames / (rate / 1000)) <= 1.5


def test_helper_arguments_are_whole_numbers_the_swift_parser_accepts():
    args, rate = tn.helper_args({"pitch_cents": 150, "speed": 0.95, "overlap": 8})
    assert args == ("--cents", "150", "--rate-milli", "950", "--overlap", "8") and rate == 950
    assert all(a.lstrip("-").isdigit() for a in args[1::2])


def test_a_reply_longer_than_the_pace_allows_is_refused(tmp_path):
    helper = write_helper(tmp_path)
    with fi.PitchPipe(helper, threading.Event(), ("--rate-milli", "800"), 1000) as pipe:
        with pytest.raises(fi.IsolationError, match="frame count"):
            for _ in range(5):
                pipe.exchange(speechlike(fi.BLOCK))


def test_reply_limits_at_normal_pace_are_the_original_ones(tmp_path):
    with fi.PitchPipe(write_helper(tmp_path), threading.Event()) as pipe:
        assert [pipe._reply_limit(n) for n in (0, 1, 7680)] == [9600, 1, 7680]


def test_swift_source_names_the_same_arguments_and_capability():
    """All a machine without Swift can check: both sides use the same words."""
    source = (SERVICE / "full_isolation_pitch.swift").read_text()
    args, _ = tn.helper_args({"speed": 1.1})
    for flag in args[::2]:
        assert f'case "{flag}"' in source
    assert '"--capabilities"' in source
    assert f'Data("{fi.CAPABILITY.decode().strip()}\\n".utf8)' in source
    for line in ("private let lead = 4800", "private let preRoll = 12000",
                 "private let block = 7680", "var cents = 100", "var rateMilli = 1000",
                 "var overlap = 16", "pitch.pitch = Float(settings.cents)",
                 "pitch.rate = Float(settings.rateMilli) / 1000",
                 "pitch.overlap = Float(settings.overlap)"):
        assert source.count(line) == 1, line
    lo, hi = tn.DESIGNED_KNOBS["pitch_cents"][1:3]
    assert -2400 <= lo and hi <= 2400 and '(-2400...2400).contains(value)' in source
    assert '(500...2000).contains(value)' in source and '(3...32).contains(value)' in source


def test_probe_survives_a_missing_or_hanging_helper(tmp_path, monkeypatch):
    monkeypatch.setattr(fi, "PROBE_SECONDS", 0.2)
    assert fi.helper_can_tune(tmp_path / "nothing") is False
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\nexec sleep 5\n")
    slow.chmod(0o755)
    assert fi.helper_can_tune(slow) is False


async def test_old_helper_hides_pitch_and_pace_and_live_speech_keeps_the_rest(
        tmp_path, monkeypatch, caplog):
    rig = Rig(tmp_path, monkeypatch, old_helper=True)
    await rig.start()
    try:
        row, _ = await rig.row(ISO)
        assert row["tunable"] and "pitch helper" in row["note"]
        assert not {"speed", "pitch_cents", "overlap"} & set(row["knobs"])
        assert "body_db" in row["knobs"]
        audio = speechlike(20000)
        tone = {"body_db": 4.0}
        assert render(rig.isolation, audio, tn.isolation_params(tone | {"pitch_cents": 200})) == render(
            rig.isolation, audio, tn.isolation_params(tone))
        await rig.save(ISO, {"pitch_cents": 200, "body_db": 4.0})
        await rig.say(ISO)
        await rig.say(ISO)
        assert len([r for r in caplog.records if "older build" in r.getMessage()]) == 1
        assert all(run in ([], ["--capabilities"]) for run in helper_runs(rig.helper))
    finally:
        await rig.stop()


# -------------------------------------------------- GET / PUT /tuning for Jarvis

async def test_get_tuning_describes_the_isolation_voice(rig):
    row, body = await rig.row(ISO)
    assert row["tunable"] and row["engine"] == "designed" and row["note"] is None
    assert row["knobs"] == [k for k, v in tn.DESIGNED_KNOBS.items() if tn.ISOLATION in v[7]]
    assert row["ranges"]["pitch_cents"] == {"label": "Pitch", "min": -400.0, "max": 600.0,
                                            "step": 10.0, "default": 100.0, "unit": "cents",
                                            "group": "delivery"}
    assert row["ranges"]["expressiveness"]["default"] == 0.9   # the model's own
    assert row["ranges"]["repetition_penalty"]["default"] == 1.5
    assert row["ranges"]["overlap"]["group"] == "advanced"
    assert set(row["notes"]) <= set(row["knobs"])
    assert ISO not in body["saved"]
    # Kokoro's top-level ranges are untouched by Jarvis's.
    assert body["ranges"]["pitch_cents"]["default"] == 0.0


async def test_a_voice_still_loading_is_not_tunable_yet(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    server = TestServer(ms.make_app(rig.engine, tuning_store=rig.store))
    async with TestClient(server) as client:
        body = await (await client.get("/tuning")).json()
        row = next(r for r in body["voices"] if r["voice"] == ISO)
        assert not row["tunable"] and row["knobs"] == [] and "cold" in row["note"]
    rig.engine.shutdown()


async def test_put_keeps_only_what_differs_and_refuses_bad_entries(rig):
    status, body = await rig.save(ISO, {"pitch_cents": 150.0000001, "body_db": 1.9,
                                        "expressiveness": 0.9, "blend": []})
    assert status == 200 and body["saved"] == {"pitch_cents": 150}
    raw = json.loads(rig.store.path.read_text())["voices"][ISO]
    assert raw == {"pitch_cents": 150}
    row, tuning_body = await rig.row(ISO)
    assert tuning_body["saved"][ISO] == {"pitch_cents": 150}
    for bad, words in (({"pitch_cents": 9000}, "between"), ({"loud": 1}, "unknown setting"),
                       ({"blend": [{"voice": "bm_daniel", "weight": 1}]}, "Kokoro"),
                       ({"top_k": "many"}, "number"), ([], "JSON object")):
        status, body = await rig.save(ISO, bad)
        assert status == 400 and words in body["error"], bad
    resp = await rig.client.put(f"/tuning/{ISO}", json={"pitch_cents": 120},
                                headers={"Origin": "http://127.0.0.1:7863"})
    assert resp.status == 403
    # Every slider back where it started saves an empty entry: the original sound.
    entry, _ = all_defaults(tn.ISOLATION)
    status, body = await rig.save(ISO, entry)
    assert status == 200 and body["saved"] == {}


async def test_saved_settings_apply_to_the_next_sentence_without_a_restart(rig):
    await rig.say(ISO)
    await rig.save(ISO, {"pitch_cents": 150, "expressiveness": 0.7, "presence_db": 1.0})
    await rig.say(ISO)
    assert rig.model.calls[-1]["temperature"] == 0.7
    assert helper_runs(rig.helper)[-1] == ["--cents", "150", "--rate-milli", "1000", "--overlap", "16"]
    assert rig.seeds == []


async def test_a_tune_replaces_the_saved_value_even_back_at_the_default(rig):
    await rig.save(ISO, {"pitch_cents": 150, "expressiveness": 0.7})
    await rig.preview(ISO, {"pitch_cents": 100})   # the slider moved back to the start
    assert helper_runs(rig.helper)[-1] == []
    assert rig.model.calls[-1]["temperature"] == 0.7   # not named: the saved value stays


async def test_a_bad_saved_entry_means_the_original_sound(rig, caplog):
    rig.store.path.parent.mkdir(parents=True, exist_ok=True)
    rig.store.path.write_text(json.dumps({"version": 1, "voices": {ISO: {"pitch_cents": 99999}}}))
    await rig.say(ISO)
    assert rig.model.calls[-1].keys() == {"text", "ref_audio", "ref_text", "lang_code",
                                          "stream", "streaming_interval"}
    assert any("tuning entry" in r.getMessage() for r in caplog.records)


async def test_a_web_page_cannot_make_him_speak_or_load_a_voice(rig):
    for path, body in (("/synthesize", {"voice": ISO, "text": "Hi."}), ("/warm", {"voice": ISO})):
        resp = await rig.client.post(path, json=body, headers={"Origin": "https://evil.example"})
        assert resp.status == 403, path
    assert rig.model.calls == []


# ------------------------------------------------- the seed and live speech first

async def test_preview_is_seeded_on_the_worker_and_live_speech_stays_varied(rig):
    one = await rig.preview(PLAIN)
    assert await rig.preview(PLAIN) == one
    values = [v for v, _ in rig.seeds]
    assert values[::2] == [ms.PREVIEW_SEED, ms.PREVIEW_SEED]
    assert len(set(values[1::2])) == 2        # fresh randomness after every preview
    assert {thread for _, thread in rig.seeds} == {"designed-tts_0"}
    count = len(rig.seeds)
    assert await rig.say(PLAIN) != await rig.say(PLAIN)
    assert len(rig.seeds) == count


async def test_preview_flag_must_be_a_boolean_and_kokoro_ignores_it(rig):
    resp = await rig.client.post("/synthesize", json={"voice": ISO, "text": "x", "preview": 1})
    assert resp.status == 400
    assert await rig.say("bm_daniel", preview=True) == b"\x05\x00"
    assert rig.daniel.calls == [("Hello.", "bm_daniel", 1.0)]
    assert rig.seeds == []


async def test_live_speech_stops_a_preview_and_the_preview_is_told_busy(rig):
    rig.model.chunks, rig.model.delay = 400, 0.01
    preview = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "A long preview.", "preview": True}))
    await until(rig.model.entered.is_set)
    await asyncio.sleep(0.05)
    rig.model.chunks = 2
    assert len(await rig.say(ISO)) > 0     # 200 with Jarvis, not 503 and the fallback
    resp = await asyncio.wait_for(preview, 5)
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    assert len(rig.seeds) == 2             # seeded, then unseeded


async def test_live_wait_for_a_stuck_preview_is_bounded(rig, monkeypatch):
    monkeypatch.setattr(ms, "PREEMPT_WAIT_S", 0.1)
    rig.model.gate = threading.Event()
    preview = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Stuck.", "preview": True}))
    await until(rig.model.entered.is_set)
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    assert (await asyncio.wait_for(preview, 5)).status == 503   # told, not left waiting


async def test_preview_is_refused_while_mortimer_speaks_and_live_against_live_is_unchanged(rig):
    rig.model.gate = threading.Event()
    live = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Speaking."}))
    await until(rig.model.entered.is_set)
    resp = await rig.client.post("/synthesize", json={"voice": ISO, "text": "Me too.", "preview": True})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Second."})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    rig.model.gate.set()
    assert (await live).status == 200


async def test_a_newer_preview_replaces_the_running_one(rig):
    rig.model.chunks, rig.model.delay = 400, 0.01
    first = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": ISO, "text": "First.", "preview": True}))
    await until(rig.model.entered.is_set)
    rig.model.chunks = 2
    assert await rig.preview(ISO, text="Second.")
    resp = await asyncio.wait_for(first, 5)
    assert resp.status == 503 and (await resp.json())["state"] == "busy"


async def test_a_waiting_sentence_blocks_previews(rig):
    rig.model.gate = threading.Event()
    preview = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Stuck.", "preview": True}))
    await until(rig.model.entered.is_set)
    live = asyncio.create_task(rig.client.post("/synthesize", json={"voice": ISO, "text": "Hi."}))
    await until(lambda: rig.designed._live_waiting == 1)
    resp = await rig.client.post("/synthesize", json={"voice": ISO, "text": "Me.", "preview": True})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    rig.model.gate.set()
    assert (await asyncio.wait_for(live, 5)).status == 200
    await asyncio.wait_for(preview, 5)
    await until(lambda: not rig.designed._busy())
    assert await rig.preview(PLAIN)   # and previews work again


# ------------------------------------- a bad saved setting keeps the original sound

def break_helper(rig, when="if opt: sys.exit(1)"):
    text = rig.helper.read_text()
    rig.helper.write_text(text.replace("m = int(opt", when + "\nm = int(opt", 1))
    return text


async def test_a_helper_that_dies_on_saved_settings_does_not_cost_jarvis(rig, caplog):
    working = break_helper(rig)
    await rig.save(ISO, {"pitch_cents": 200})
    for _ in range(2):
        assert await rig.say(ISO)              # Jarvis, not 503 and the fallback voice
        assert helper_runs(rig.helper)[-2:] == [
            ["--cents", "200", "--rate-milli", "1000", "--overlap", "16"], []]
    row, _ = await rig.row(ISO)
    assert "original sound" in row["note"]
    assert (await rig.row(PLAIN))[0]["note"] is None
    logged = [r.getMessage() for r in caplog.records if "could not be spoken" in r.getMessage()]
    assert len(logged) == 1 and ISO in logged[0]
    assert "Hello." not in caplog.text
    rig.helper.write_text(working)             # it recovers: the note goes
    await rig.say(ISO)
    assert (await rig.row(ISO))[0]["note"] is None


@pytest.mark.parametrize("voice", [ISO, PLAIN])
async def test_a_value_the_model_refuses_does_not_cost_the_voice(rig, voice):
    rig.model.refuses = "temperature"
    await rig.save(voice, {"expressiveness": 0.5, "gain_db": -3})
    assert await rig.say(voice)
    assert "temperature" in rig.model.calls[0] and "temperature" not in rig.model.calls[1]
    assert (await rig.row(voice))[0]["note"]
    await rig.save(voice, {"gain_db": -3})     # a save settles it
    assert (await rig.row(voice))[0]["note"] is None


async def test_without_saved_settings_there_is_no_second_go(rig):
    rig.model.generate = lambda **kw: rig.model.calls.append(kw) or 1 / 0
    for voice, status in ((ISO, 503), (PLAIN, 500)):
        resp = await rig.client.post("/synthesize", json={"voice": voice, "text": "Hi."})
        assert resp.status == status
        await until(lambda: not rig.designed._busy())
    assert len(rig.model.calls) == 2


async def test_a_voice_that_is_simply_broken_is_not_blamed_on_the_settings(rig):
    await rig.save(PLAIN, {"gain_db": -3})
    rig.model.generate = lambda **kw: rig.model.calls.append(kw) or 1 / 0
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    assert resp.status == 500 and len(rig.model.calls) == 2
    assert (await rig.row(PLAIN))[0]["note"] is None


async def test_previews_do_not_get_a_second_go(rig):
    rig.model.refuses = "temperature"
    resp = await rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Hi.", "tune": {"expressiveness": 0.5}, "preview": True})
    assert resp.status == 500 and len(rig.model.calls) == 1


def test_model_defaults_are_unknown_rather_than_wrong():
    assert tn.model_defaults(object()) is None
    broken = types.SimpleNamespace(_resolve_generation_options=lambda **_: {"temperature": "hot"})
    assert tn.model_defaults(broken) is None
    found = tn.model_defaults(FakeModel())
    assert found == {"expressiveness": 0.9, "top_p": 1.0, "top_k": 50, "repetition_penalty": 1.5}


# ------------------------------------------------- a clip to compare with


def _voice_folder(tmp_path, compare, rate=24000, seconds=1, channels=1):
    import hashlib
    import json
    import wave

    folder = tmp_path / "designed" / "jarvis"
    folder.mkdir(parents=True)
    (folder / "reference.wav").write_bytes(b"reference")
    pcm = bytes(range(256)) * (2 * rate * seconds * channels // 256 + 1)
    pcm = pcm[:2 * rate * seconds * channels]
    with wave.open(str(folder / "compare.wav"), "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(pcm)
    (folder / "voice.json").write_text(json.dumps({
        "voice": "designed:jarvis", "model": "fake/model", "ref_audio": "reference.wav",
        "ref_text": "hello", "reference_sha256": hashlib.sha256(b"reference").hexdigest(),
        "compare": compare}))
    return ms.discover_designed_voices(tmp_path / "designed"), pcm


GOOD_CLIP = {"audio": "compare.wav", "text": "At your service.", "label": "Movie sample"}


async def test_the_comparison_clip_is_listed_and_played_but_never_reaches_the_model(tmp_path):
    voices, pcm = _voice_folder(tmp_path, GOOD_CLIP)
    model, loaded = FakeModel(), []
    designed = ms.DesignedVoiceEngine(voices, load_model=lambda _: model,
                                      load_reference=lambda path: loaded.append(path) or "ref")
    engine = ms.CombinedEngine(Daniel(), designed)
    server = TestServer(ms.make_app(engine, tuning_store=tn.TuningStore(tmp_path / "tuning.json")))
    client = TestClient(server)
    await client.start_server()
    try:
        body = await (await client.get("/tuning")).json()
        rows = {row["voice"]: row for row in body["voices"]}
        # Listed before the voice has loaded, too.
        assert rows["designed:jarvis"]["compare"] == {"label": "Movie sample", "text": "At your service."}
        assert all("compare" not in row for name, row in rows.items() if name != "designed:jarvis")
        reply = await client.get("/compare/designed:jarvis")
        assert reply.status == 200 and reply.headers["X-Sample-Rate"] == "24000"
        assert await reply.read() == pcm
        assert (await client.get("/compare/designed:jarvis", headers={"Origin": "http://x"})).status == 403
        assert (await client.get("/compare/nobody")).status == 404
        designed.warm("designed:jarvis")
        await until(lambda: designed.states()["designed:jarvis"] == "ready")
        assert [Path(path).name for path in loaded] == ["reference.wav"]
    finally:
        await client.close()
        engine.shutdown()


@pytest.mark.parametrize("compare,shape", [
    ({**GOOD_CLIP, "audio": "../compare.wav"}, {}),
    ({**GOOD_CLIP, "audio": "missing.wav"}, {}),
    ({**GOOD_CLIP, "text": " "}, {}),
    ("compare.wav", {}),
    (GOOD_CLIP, {"rate": 16000}),
    (GOOD_CLIP, {"channels": 2}),
    (GOOD_CLIP, {"seconds": 31}),
])
def test_a_bad_comparison_clip_never_costs_the_voice(tmp_path, compare, shape):
    voices, _ = _voice_folder(tmp_path, compare, **shape)
    assert voices["designed:jarvis"].compare is None
