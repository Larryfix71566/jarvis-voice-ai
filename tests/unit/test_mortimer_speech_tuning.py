"""Live tuning of the local speech service: settings, effects, previews, routes.

Everything native is faked: the voice model, the denoiser, Kokoro and the pitch
helper (a small script that speaks the real pipe protocol). What is real is the
service's own code from the HTTP request to the PCM bytes. The Swift helper,
MLX and the ONNX denoiser are NOT exercised here.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest
from aiohttp import ClientPayloadError, ClientTimeout
from aiohttp.test_utils import TestClient, TestServer
from scipy.signal import firwin, lfilter

SERVICE = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"
spec = importlib.util.spec_from_file_location("mortimer_speech_tuning_under_test",
                                              SERVICE / "mortimer_speech.py")
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)
tuning = ms.tuning
import full_isolation as fi  # noqa: E402  (the service puts its folder on the path)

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
# Plain Python, started bare: it is launched hundreds of times.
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
        self.threads = set()

    def reset(self):
        self.threads.add(threading.current_thread().name)

    def run(self, samples, rate):
        self.threads.add(threading.current_thread().name)
        assert rate == RATE
        return Denoised(np.repeat(samples, 2)[1 if len(samples) % 2 else 0:])

    def flush(self):
        return Denoised(np.zeros(961))


class Closing:
    """A generator that remembers whether anyone closed it. (Python would close
    an abandoned real one by itself and hide the omission.)"""

    def __init__(self, source):
        self.source, self.closed = source, 0

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.source)

    def close(self):
        self.closed += 1


class FakeModel:
    """Unseeded, each take differs; the seed reaches it only on its own thread."""

    def __init__(self):
        self.calls = []
        self.chunks = 3
        self.delay = 0.0
        self.gate = None
        self.entered = threading.Event()
        self.random = threading.local()
        self.level = 0.3
        self.refuses = None   # a generate() argument this model chokes on
        self.runs = []
        self.generate_config = {"temperature": 0.9, "top_k": 50, "top_p": 1.0,
                                "repetition_penalty": 1.05, "max_new_tokens": 8192}

    def seed(self, value):
        self.random.rng = np.random.default_rng(value)

    def generate(self, **kw):
        self.calls.append(kw)
        if self.refuses is not None and self.refuses in kw:
            raise ValueError(f"cannot do {self.refuses}")
        run = Closing(self._chunks(kw))
        self.runs.append(run)
        return run

    def _chunks(self, kw):
        rng = getattr(self.random, "rng", None) or np.random.default_rng()
        heat = kw.get("temperature", 0.9)
        for _ in range(self.chunks):
            self.entered.set()
            if self.gate is not None:
                self.gate.wait(timeout=5)
            time.sleep(self.delay)
            noise = rng.normal(0, 0.01 * heat, 7680).astype(np.float32)
            yield types.SimpleNamespace(sample_rate=RATE, audio=speechlike(7680, self.level) + noise)


class FakeKokoroLib:
    """Stands in for kokoro_onnx.Kokoro."""

    def __init__(self, *_):
        self.speeds = []
        self.delay = 0.0
        self.refuses = None   # a speed it chokes on

    def get_voices(self):
        return ["bm_daniel", "af_x"]

    async def create_stream(self, text, voice, speed, lang):
        self.speeds.append(speed)
        if speed == self.refuses:
            raise ValueError("bad speed")
        for _ in range(3):
            await asyncio.sleep(self.delay)
            yield speechlike(int(2400 / speed)), RATE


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


def render(isolation, audio, settings=None, chunk=7000) -> bytes:
    stop = threading.Event()
    stream = isolation.stream(stop, settings) if settings is not None else isolation.stream(stop)
    with stream as effect:
        out = [p for i in range(0, len(audio), chunk) for p in effect.feed(audio[i:i + chunk])]
        return b"".join(out + list(effect.finish()))


async def serve(engine):
    server = TestServer(ms.make_app(engine))
    # Test servers cancel a handler whose client left, as the real one does. A
    # request nobody ends must fail its test soon, not after aiohttp's minutes.
    await server.start_server(shutdown_timeout=1)
    client = TestClient(server, timeout=ClientTimeout(total=8))
    await client.start_server()
    return client


class Rig:
    """The whole service: Kokoro, a plain designed voice and an isolation voice."""

    def __init__(self, tmp_path, monkeypatch, old_helper=False):
        self.model = FakeModel()
        self.isolation, self.helper = make_isolation(tmp_path, monkeypatch, old_helper)
        self.seeds = []
        self.path = tmp_path / "models" / "tuning.json"
        self.store = tuning.TuningStore(self.path)
        monkeypatch.setitem(sys.modules, "kokoro_onnx",
                            types.SimpleNamespace(Kokoro=FakeKokoroLib))
        self.kokoro = ms.KokoroEngine(Path("m"), Path("v"), self.store)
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
            load_isolation=lambda _: self.isolation, seed=seed, store=self.store)
        self.engine = ms.CombinedEngine(self.kokoro, self.designed)

    async def start(self):
        for voice in (ISO, PLAIN):
            self.designed.warm(voice)
        await until(lambda: set(self.designed.states().values()) == {"ready"})
        self.client = await serve(self.engine)

    async def stop(self):
        if self.model.gate is not None:
            self.model.gate.set()
        await self.client.close()
        self.engine.shutdown()

    async def preview(self, voice, settings=None, text="Hello.", **extra):
        body = {"voice": voice, "text": text, "settings": settings or {}, **extra}
        resp = await self.client.post("/tune/preview", json=body)
        assert resp.status == 200, await resp.text()
        return resp.headers["X-Tune-Cached"], await resp.read()

    async def say(self, voice, **extra):
        resp = await self.client.post("/synthesize", json={"voice": voice, "text": "Hello.", **extra})
        assert resp.status == 200, await resp.text()
        return await resp.read()

    async def save(self, voice, settings):
        resp = await self.client.put("/tune/settings", json={"voice": voice, "settings": settings})
        return resp.status, await resp.json()


async def until(ready, timeout=5):
    end = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.005)


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    await r.start()
    yield r
    await r.stop()


# ------------------------------------------------- nothing saved, nothing moved

def original_peaking(frequency, q, db):
    """Copied from full_isolation.py as it was before tuning (8150604)."""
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


def test_default_effect_is_bit_identical_and_runs_the_original_command(tmp_path, monkeypatch):
    isolation, helper = make_isolation(tmp_path, monkeypatch)
    audio = speechlike(30001, 1.4)  # loud enough that the original clipping shows
    want = original_render(audio)
    assert np.abs(np.frombuffer(want, "<i2")).max() == 32767
    assert render(isolation, audio) == want
    assert render(isolation, audio, {}) == want
    # one proof at load, one question, two renders: no arguments when speaking
    assert helper_runs(helper) == [[], ["--capabilities"], [], []]


def test_default_filters_are_the_original_coefficients():
    stream = fi.IsolationStream(None, None, None)
    assert [(f._b, f._a) for f in [stream._richness, *stream._clarity]] == [
        original_peaking(*band) for band in ORIGINAL_BANDS]


def test_every_control_default_means_nothing_to_store():
    for kind in (tuning.KOKORO, tuning.DESIGNED, tuning.ISOLATION):
        controls = tuning.controls_for(kind)
        assert len({c.id for c in controls}) == len(controls)
        assert tuning.validate(kind, {c.id: c.default for c in controls}) == {}
        for edge in ("min", "max"):  # both ends are on the slider's own grid
            for c in controls:
                got = tuning.validate(kind, {c.id: getattr(c, edge)})
                assert got == {c.id: getattr(c, edge)}, c.id


async def test_untuned_speech_calls_the_model_exactly_as_before(rig):
    await rig.say(ISO)
    assert rig.model.calls == [{
        "text": "Hello.", "ref_audio": "ref", "ref_text": "hello", "lang_code": "english",
        "stream": True, "streaming_interval": 0.32}]
    assert rig.seeds == []  # live speech is never seeded
    await rig.say("bm_daniel")
    assert rig.kokoro._kokoro.speeds == [1.0]
    assert not rig.path.exists()


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_pcm_without_level_settings_is_the_original_formula(dtype):
    audio = np.array([0, 0.5, -0.5, 0.9, -0.95, 2, -3], dtype=dtype)
    want = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    assert tuning.to_pcm(audio, {}) == want
    assert tuning.to_pcm(audio, {"pitch_cents": 300, "pace": 1.1, "overlap": 8}) == want
    assert tuning.to_pcm(audio, {"clarity_db": 2.0}) != want


# ------------------------------------------------------- each setting does something

ISOLATION_CHANGES = {
    "pitch_cents": 200, "pace": 1.1, "overlap": 8, "volume_db": -6.0,
    "warmth_db": 4.0, "body_db": 2.0, "clarity_db": -3.0, "crispness_db": 3.0,
    "warmth_hz": 150.0, "body_hz": 500.0, "clarity_hz": 4000.0, "crispness_hz": 8000.0,
    "warmth_q": 2.0, "body_q": 2.0, "clarity_q": 2.0, "crispness_q": 2.5,
}


def test_the_change_list_covers_every_effect_and_output_control():
    assert set(ISOLATION_CHANGES) == {
        c.id for c in tuning.controls_for(tuning.ISOLATION) if c.stage != "model"}


async def test_effect_settings_reuse_the_take_and_change_the_sound(rig):
    cached, base = await rig.preview(ISO)
    assert cached == "0"
    for key, value in ISOLATION_CHANGES.items():
        cached, pcm = await rig.preview(ISO, {key: value})
        assert cached == "1", key
        assert pcm != base, key
    assert await rig.preview(ISO) == ("1", base)  # and back again, exactly
    assert len(rig.model.calls) == 1
    # Everything that touches the denoiser ran on the one worker thread.
    assert rig.isolation._denoiser.threads == {"designed-tts_0"}


@pytest.mark.parametrize("key,arg,value", [
    ("expressiveness", "temperature", 0.6), ("top_p", "top_p", 0.8),
    ("top_k", "top_k", 20), ("repetition_penalty", "repetition_penalty", 1.8)])
async def test_model_settings_reach_generate_and_need_a_new_take(rig, key, arg, value):
    await rig.preview(PLAIN)
    cached, _ = await rig.preview(PLAIN, {key: value})
    assert cached == "0"
    base, tuned = rig.model.calls
    assert tuned == base | {arg: value}
    assert type(tuned[arg]) is type(value)


async def test_top_k_is_a_whole_number_even_when_the_page_sends_a_float(rig):
    await rig.preview(PLAIN, {"top_k": 20.0})
    assert type(rig.model.calls[0]["top_k"]) is int  # mlx refuses 20.0


async def test_kokoro_pace_needs_a_new_take_and_volume_does_not(rig):
    _, base = await rig.preview("bm_daniel")
    cached, quick = await rig.preview("bm_daniel", {"pace": 1.25})
    assert cached == "0" and len(quick) < len(base)
    cached, quiet = await rig.preview("bm_daniel", {"volume_db": -6})
    assert cached == "1" and len(quiet) == len(base)
    ratio = np.abs(np.frombuffer(quiet, "<i2")).max() / np.abs(np.frombuffer(base, "<i2")).max()
    assert ratio == pytest.approx(10 ** (-6 / 20), abs=0.001)
    assert rig.kokoro._kokoro.speeds == [1.0, 1.25]
    # The same sentence sounds the same whatever the seed, so the take is reused.
    assert (await rig.preview("bm_daniel", seed=99))[0] == "1"


# -------------------------------------------------------------------- the limiter

def test_limiter_leaves_quiet_audio_alone_and_never_exceeds_full_scale():
    x = np.linspace(-40, 40, 200001)
    y = tuning.soft_limit(x)
    inside = np.abs(x) <= tuning.LIMIT_KNEE
    assert np.array_equal(y[inside], x[inside])
    assert np.all(np.abs(y) <= 1.0) and np.all(np.diff(y) >= 0)
    assert np.abs(np.diff(tuning.soft_limit(np.linspace(0.7, 0.9, 2001)), 2)).max() < 1e-6  # no kink


def test_volume_is_applied_before_the_limiter():
    audio = np.array([0.1, 0.5, 0.7, 0.9, -0.9])
    louder = 10 ** (6 / 20)
    want = (tuning.soft_limit(audio * louder) * 32767).astype("<i2")
    got = np.frombuffer(tuning.to_pcm(audio, {"volume_db": 6.0}), "<i2")
    assert np.array_equal(got, want)
    assert 0.8 * 32767 < got[2] < got[3] < 32767  # eased, neither one cut flat


def test_everything_at_maximum_stays_in_range(tmp_path, monkeypatch):
    isolation, _ = make_isolation(tmp_path, monkeypatch)
    loud = {f"{band}_db": 6.0 for band in fi.EQ_BANDS} | {"volume_db": 6.0}
    floats = []
    real = fi.to_pcm
    monkeypatch.setattr(fi, "to_pcm", lambda a, s: floats.append(a) or real(a, s))
    pcm = np.frombuffer(render(isolation, speechlike(30000, 6.0), loud), "<i2").astype(int)
    before = np.concatenate(floats)
    assert np.abs(before).max() > 4  # far past full scale going in
    assert 32000 < np.abs(pcm).max() <= 32767
    # A 16-bit overflow would flip the sign of the loudest samples.
    heard = np.abs(before) > 0.01
    assert np.array_equal(np.sign(pcm[heard]), np.sign(before[heard]))


# ------------------------------------------------------------------ pitch helper

@pytest.mark.parametrize("pace", [0.8, 0.9, 1.0, 1.1, 1.25])
@pytest.mark.parametrize("frames", [1, 7680, 7681, 60007])
def test_framing_holds_at_every_pace(tmp_path, pace, frames):
    helper = write_helper(tmp_path)
    settings = tuning.validate(tuning.ISOLATION, {"pace": pace, "pitch_cents": 0})
    args, rate = fi.helper_settings(settings)
    assert rate == round(pace * 1000)
    audio = speechlike(frames)
    with fi.PitchPipe(helper, threading.Event(), args, rate) as pipe:
        replies = [len(pipe.exchange(audio[i:i + fi.BLOCK])) for i in range(0, frames, fi.BLOCK)]
        replies.append(len(pipe.exchange(())))
    tail = max(4800, math.ceil(4800 * 1000 / rate))
    assert abs(sum(replies) - tail - frames / (rate / 1000)) <= 1.5


def test_a_reply_longer_than_the_pace_allows_is_refused(tmp_path):
    """The helper runs slow, so it returns more than normal pace may."""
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
    args, _ = fi.helper_settings({"pace": 1.1})
    for flag in args[::2]:
        assert f'case "{flag}"' in source
    assert '"--capabilities"' in source
    assert f'Data("{fi.CAPABILITY.decode().strip()}\\n".utf8)' in source


def test_swift_source_keeps_the_original_sound_and_framing():
    """Text only, since nothing here can compile it: the numbers that make
    "no arguments" mean the original sound, and the tail that keeps word ends."""
    source = (SERVICE / "full_isolation_pitch.swift").read_text()
    for line in ("private let lead = 4800", "private let preRoll = 12000",
                 "private let block = 7680", "var cents = 100", "var rateMilli = 1000",
                 "var overlap = 16", "pitch.pitch = Float(settings.cents)",
                 "pitch.rate = Float(settings.rateMilli) / 1000",
                 "pitch.overlap = Float(settings.overlap)",
                 "let tail = max(Int64(lead), outputCeil(Int64(lead)))",
                 "render(to: outputFloor(offered) + tail, sendFrom: start)"):
        assert source.count(line) == 1, line


def test_probe_survives_a_missing_or_hanging_helper(tmp_path, monkeypatch):
    monkeypatch.setattr(fi, "PROBE_SECONDS", 0.2)
    assert fi.helper_can_tune(tmp_path / "nothing") is False
    slow = tmp_path / "slow"
    slow.write_text("#!/bin/sh\nexec sleep 5\n")
    slow.chmod(0o755)
    assert fi.helper_can_tune(slow) is False


def test_one_slow_start_does_not_make_the_helper_old(tmp_path, monkeypatch):
    monkeypatch.setattr(fi, "PROBE_SECONDS", 0.5)
    helper = tmp_path / "helper"
    helper.write_text(f"#!/bin/sh\nif [ ! -e {tmp_path}/warm ]; then : > {tmp_path}/warm; "
                      "exec sleep 5; fi\necho tune-1\n")
    helper.chmod(0o755)
    assert fi.helper_can_tune(helper) is True


async def test_old_helper_live_speech_keeps_pitch_and_applies_the_rest(
        tmp_path, monkeypatch, caplog):
    rig = Rig(tmp_path, monkeypatch, old_helper=True)
    await rig.start()
    try:
        state = await (await rig.client.get("/tune/state")).json()
        iso = next(v for v in state["voices"] if v["voice"] == ISO)
        assert iso["helper_can_tune"] is False and "older build" in iso["warning"]
        for key, value in (("pitch_cents", 200), ("pace", 0.9), ("overlap", 8)):
            resp = await rig.client.post("/tune/preview", json={
                "voice": ISO, "text": "Hello.", "settings": {key: value}})
            assert resp.status == 409 and "older build" in (await resp.json())["error"]
        assert (await rig.preview(ISO, {"warmth_db": 4}))[0] == "0"  # tone still works

        # The same take through the live path, with and without the pitch asked for.
        audio = speechlike(20000)
        tone = {"warmth_db": 4.0}
        assert render(rig.isolation, audio, tone | {"pitch_cents": 200, "pace": 0.9}) == render(
            rig.isolation, audio, tone)
        status, saved = await rig.save(ISO, {"pitch_cents": 200, "warmth_db": 4})
        assert status == 200 and "older build" in saved["warning"]
        await rig.say(ISO)
        await rig.say(ISO)
        warnings = [r for r in caplog.records if "older build" in r.getMessage()]
        assert len(warnings) == 1
        assert all(run in ([], ["--capabilities"]) for run in helper_runs(rig.helper))
    finally:
        await rig.stop()


# ----------------------------------------------------------- saving and live speech

async def test_saved_settings_apply_to_the_next_sentence_without_a_restart(rig):
    status, body = await rig.save(ISO, {"pitch_cents": 150, "expressiveness": 0.7, "clarity_db": 1.8})
    assert (status, body) == (200, {"ok": True, "voice": ISO, "warning": None,
                                    "saved": {"pitch_cents": 150, "expressiveness": 0.7}})
    await rig.say(ISO)
    assert rig.model.calls[-1]["temperature"] == 0.7
    assert helper_runs(rig.helper)[-1] == ["--cents", "150", "--rate-milli", "1000",
                                           "--overlap", "16"]
    await rig.say(PLAIN)  # another voice is not affected
    assert "temperature" not in rig.model.calls[-1]
    # a new process reads the same file
    assert tuning.TuningStore(rig.path).get(ISO, tuning.ISOLATION) == body["saved"]

    resp = await rig.client.delete("/tune/settings", json={"voice": ISO})
    assert await resp.json() == {"ok": True, "voice": ISO, "saved": {}, "warning": None}
    await rig.say(ISO)
    assert "temperature" not in rig.model.calls[-1] and helper_runs(rig.helper)[-1] == []


async def test_saving_replaces_the_whole_set_for_that_voice(rig):
    await rig.save(PLAIN, {"volume_db": -3, "top_k": 20})
    assert (await rig.save(PLAIN, {"top_k": 30}))[1]["saved"] == {"top_k": 30}


async def test_saved_kokoro_pace_applies_only_when_the_caller_names_no_speed(rig):
    await rig.save("bm_daniel", {"pace": 1.2, "volume_db": -6})
    tuned = await rig.say("bm_daniel")
    explicit = await rig.say("bm_daniel", speed=1.0)
    await rig.say("bm_daniel", speed=0.6)
    assert rig.kokoro._kokoro.speeds == [1.2, 1.0, 0.6]
    assert len(tuned) < len(explicit)


async def test_preview_does_not_save_or_change_live_speech(rig):
    await rig.preview(ISO, {"pitch_cents": 300})
    await rig.say(ISO)
    assert helper_runs(rig.helper)[-1] == []
    assert not rig.path.exists()


async def test_the_bots_own_client_hears_the_saved_sound_unchanged(rig):
    """Across the real boundary: no bot change is needed for tuning."""
    from pipecat.frames.frames import ErrorFrame, TTSAudioRawFrame

    from jarvis.bot.local_tts import LocalSpeechTTSService

    svc = LocalSpeechTTSService(base_url=str(rig.client.make_url("")), voice="bm_daniel")
    svc._sample_rate = 24000  # normally set by the StartFrame

    async def heard():
        frames = [f async for f in svc.run_tts("Hello.", "ctx")]
        assert not [f for f in frames if isinstance(f, ErrorFrame)]
        return b"".join(f.audio for f in frames if isinstance(f, TTSAudioRawFrame))

    before = await heard()
    await rig.save("bm_daniel", {"pace": 1.25})
    after = await heard()
    assert before and len(after) < len(before)
    assert rig.kokoro._kokoro.speeds == [1.0, 1.25]


# ------------------------------------------------------------------------ the seed

async def test_seed_is_set_on_the_worker_and_live_speech_stays_varied(rig):
    _, one = await rig.preview(PLAIN, seed=7)
    _, other = await rig.preview(PLAIN, seed=8)
    assert one != other
    rig.designed._takes = tuning.TakeCache()  # forget the takes: speak again
    assert await rig.preview(PLAIN, seed=7) == ("0", one)

    values = [v for v, _ in rig.seeds]
    assert values[::2] == [7, 8, 7]
    assert len(set(values[1::2])) == 3  # fresh randomness after every preview
    assert {thread for _, thread in rig.seeds} == {"designed-tts_0"}

    count = len(rig.seeds)
    assert await rig.say(PLAIN) != await rig.say(PLAIN)
    assert len(rig.seeds) == count


async def test_a_cached_preview_does_not_touch_the_random_state(rig):
    await rig.preview(PLAIN)
    count = len(rig.seeds)
    assert (await rig.preview(PLAIN, {"volume_db": 3}))[0] == "1"
    assert len(rig.seeds) == count


def test_the_take_cache_is_small_and_keeps_only_usable_takes():
    cache = tuning.TakeCache()
    for i in range(cache.MAX_TAKES + 1):
        cache.put(("take", i), [np.zeros(3)])
    assert cache.get(("take", 0)) is None and cache.get(("take", 1)) is not None
    cache.put("empty", [np.zeros(0)])
    cache.put("long", [np.zeros(cache.MAX_SAMPLES + 1)])
    assert cache.get("empty") is None and cache.get("long") is None


# ------------------------------------------------------- live speech comes first

async def test_live_speech_cuts_off_a_preview_instead_of_falling_back(rig):
    rig.model.chunks, rig.model.delay = 400, 0.01
    preview = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": PLAIN, "text": "A long preview.", "settings": {}}))
    await until(rig.model.entered.is_set)
    await asyncio.sleep(0.05)
    rig.model.chunks = 2
    assert len(await rig.say(ISO)) > 0  # 200, not 503 and the other voice
    resp = await asyncio.wait_for(preview, 5)
    if resp.status == 200:  # audio had started: the stream is cut, not finished
        with pytest.raises(ClientPayloadError):
            await resp.read()
    else:
        assert resp.status == 503 and (await resp.json())["state"] == "speaking"
    # the unfinished take was not kept, and its randomness was not left behind
    assert not rig.designed._takes._takes
    assert len(rig.seeds) == 2


async def test_live_wait_for_a_stuck_preview_is_bounded(rig, monkeypatch):
    monkeypatch.setattr(ms, "PREEMPT_WAIT_S", 0.1)
    rig.model.gate = threading.Event()
    preview = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": PLAIN, "text": "Stuck."}))
    await until(rig.model.entered.is_set)
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    assert (await asyncio.wait_for(preview, 5)).status == 503  # the listener was told, not left waiting


@pytest.mark.parametrize("voice", [ISO, PLAIN, "bm_daniel"])
async def test_preview_is_refused_while_mortimer_speaks(rig, voice):
    rig.model.gate = threading.Event()
    live = asyncio.create_task(rig.client.post("/synthesize", json={
        "voice": PLAIN, "text": "Speaking."}))
    await until(rig.model.entered.is_set)
    resp = await rig.client.post("/tune/preview", json={"voice": voice, "text": "Me too."})
    assert resp.status == 503
    body = await resp.json()
    assert body["state"] == "speaking" and "speaking" in body["error"]
    # live against live is unchanged
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Second."})
    assert resp.status == 503 and (await resp.json())["state"] == "busy"
    rig.model.gate.set()
    assert (await live).status == 200


async def test_kokoro_speaking_also_refuses_previews_and_ends_a_running_one(rig):
    rig.kokoro._kokoro.delay = 0.1
    preview = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": "bm_daniel", "text": "Preview."}))
    await until(lambda: rig.kokoro._halt is not None)
    live = asyncio.create_task(rig.say("bm_daniel"))
    await until(lambda: rig.kokoro.speaking)
    resp = await rig.client.post("/tune/preview", json={"voice": ISO, "text": "Hi."})
    assert resp.status == 503 and (await resp.json())["state"] == "speaking"
    assert (await asyncio.wait_for(preview, 5)).status == 503
    assert await live
    assert not rig.kokoro.speaking


async def test_a_newer_preview_replaces_the_running_one(rig):
    rig.model.chunks, rig.model.delay = 400, 0.01
    first = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": ISO, "text": "First.", "settings": {}}))
    await until(rig.model.entered.is_set)
    rig.model.chunks = 2
    assert (await rig.preview(ISO, text="Second."))[0] == "0"
    resp = await asyncio.wait_for(first, 5)
    assert resp.status in (200, 503)
    if resp.status == 503:
        assert (await resp.json())["state"] == "replaced"


async def test_kokoro_speech_stops_a_designed_preview(rig):
    rig.model.gate = threading.Event()
    preview = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": PLAIN, "text": "Preview."}))
    await until(rig.model.entered.is_set)
    assert await rig.say("bm_daniel")
    resp = await asyncio.wait_for(preview, 5)
    assert resp.status == 503 and (await resp.json())["state"] == "speaking"


@pytest.mark.parametrize("running,newer", [(PLAIN, "bm_daniel"), ("bm_daniel", PLAIN)])
async def test_a_preview_replaces_one_on_the_other_engine(rig, running, newer):
    rig.model.gate = threading.Event()
    rig.kokoro._kokoro.delay = 0.1
    first = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": running, "text": "First."}))
    await until(lambda: rig.model.entered.is_set() or rig.kokoro._halt is not None)
    second = asyncio.create_task(rig.preview(newer))
    resp = await asyncio.wait_for(first, 5)
    assert resp.status == 503 and (await resp.json())["state"] == "replaced"
    rig.model.gate.set()
    assert (await second)[1]


async def test_a_waiting_sentence_blocks_previews_and_lets_go_when_the_client_leaves(rig):
    rig.model.gate = threading.Event()
    preview = asyncio.create_task(rig.client.post("/tune/preview", json={
        "voice": PLAIN, "text": "Stuck."}))
    await until(rig.model.entered.is_set)
    live = asyncio.create_task(rig.client.post("/synthesize", json={"voice": ISO, "text": "Hi."}))
    await until(lambda: rig.designed._live_waiting == 1)
    resp = await rig.client.post("/tune/preview", json={"voice": ISO, "text": "Me too."})
    assert resp.status == 503 and (await resp.json())["state"] == "speaking"
    live.cancel()
    await until(lambda: rig.designed._live_waiting == 0)
    await asyncio.wait_for(preview, 5)
    rig.model.gate.set()
    await until(lambda: not rig.designed._busy())
    assert (await rig.preview(PLAIN))[1]  # and previews work again


async def test_a_cancelled_preview_is_told_at_once_and_plays_nothing_more(rig):
    rig.model.chunks = 10
    _, audio = rig.designed.preview("Hello.", PLAIN, {}, 1)
    assert await anext(audio)
    await until(rig.designed._queue.full)  # two chunks are ready and waiting
    rig.designed.cancel_preview("speaking")
    with pytest.raises(ms.VoiceNotReady, match="speaking"):
        await asyncio.wait_for(anext(audio), 2)
    await until(lambda: not rig.designed._busy())


async def test_an_interrupted_take_is_never_kept(rig):
    rig.model.gate = threading.Event()
    _, audio = rig.designed.preview("Hello.", PLAIN, {}, 1)
    first = asyncio.ensure_future(anext(audio))
    await until(rig.model.entered.is_set)
    rig.designed.cancel_preview()     # while the model is making a chunk
    rig.model.gate.set()
    with pytest.raises(ms.VoiceNotReady):
        await asyncio.wait_for(first, 2)
    await until(lambda: not rig.designed._busy())
    assert not rig.designed._takes._takes

    _, audio = rig.kokoro.preview("Hello.", "bm_daniel", {}, 1)
    await anext(audio)
    await audio.aclose()
    assert not rig.kokoro._takes._takes and rig.kokoro._halt is None


async def test_the_model_is_closed_after_a_full_and_a_broken_off_sentence(rig):
    await rig.say(PLAIN)
    rig.model.chunks = 50
    audio = rig.designed.stream("Hello.", PLAIN, None)
    await anext(audio)
    await audio.aclose()
    await until(lambda: not rig.designed._busy())
    assert [run.closed for run in rig.model.runs] == [1, 1]


async def test_a_take_belongs_to_one_voice_and_one_sentence(rig):
    assert (await rig.preview("bm_daniel", text="One."))[0] == "0"
    assert (await rig.preview("af_x", text="One."))[0] == "0"
    assert (await rig.preview("bm_daniel", text="Two."))[0] == "0"
    assert (await rig.preview("bm_daniel", text="One."))[0] == "1"
    assert (await rig.preview(PLAIN, text="One."))[0] == "0"
    assert (await rig.preview(ISO, text="One."))[0] == "0"
    assert (await rig.preview(ISO, text="Two."))[0] == "0"


# ----------------------------------------------- saved settings that do not work

async def warning_for(rig, voice):
    state = await (await rig.client.get("/tune/state")).json()
    return next(v for v in state["voices"] if v["voice"] == voice)["warning"]


def break_helper(rig, when="if opt: sys.exit(1)"):
    text = rig.helper.read_text()
    rig.helper.write_text(text.replace("m = int(opt", when + "\nm = int(opt", 1))
    return text


async def test_a_helper_that_dies_on_saved_settings_does_not_cost_the_voice(rig, caplog):
    working = break_helper(rig)
    assert (await rig.save(ISO, {"pitch_cents": 200}))[1]["warning"] is None  # a plain save
    for _ in range(2):
        assert await rig.say(ISO)              # Jarvis, not 503 and the fallback
        assert helper_runs(rig.helper)[-2:] == [
            ["--cents", "200", "--rate-milli", "1000", "--overlap", "16"], []]
    assert "original sound" in await warning_for(rig, ISO)
    assert await warning_for(rig, PLAIN) is None
    logged = [r.getMessage() for r in caplog.records if "could not be spoken" in r.getMessage()]
    assert len(logged) == 1 and ISO in logged[0]
    assert "Hello." not in caplog.text

    rig.helper.write_text(working)             # it recovers: the warning goes
    await rig.say(ISO)
    assert await warning_for(rig, ISO) is None


@pytest.mark.parametrize("voice", [ISO, PLAIN])
async def test_a_value_the_model_refuses_does_not_cost_the_voice(rig, voice):
    rig.model.refuses = "temperature"
    await rig.save(voice, {"expressiveness": 0.5, "volume_db": -3})
    assert await rig.say(voice)
    assert "temperature" in rig.model.calls[0] and "temperature" not in rig.model.calls[1]
    assert await warning_for(rig, voice)
    await rig.save(voice, {"volume_db": -3})   # a save settles it
    assert await warning_for(rig, voice) is None
    await rig.say(voice)
    assert len(rig.model.calls) == 3


async def test_settings_that_leave_the_model_silent_are_tried_without_too(rig):
    chunks = rig.model._chunks
    rig.model._chunks = lambda kw: iter(()) if "top_k" in kw else chunks(kw)
    await rig.save(PLAIN, {"top_k": 20})
    assert await rig.say(PLAIN)
    assert await warning_for(rig, PLAIN)


async def test_kokoro_gets_the_same_second_go(rig):
    rig.kokoro._kokoro.refuses = 1.2
    original = await rig.say("bm_daniel")
    await rig.save("bm_daniel", {"pace": 1.2, "volume_db": -6})
    assert await rig.say("bm_daniel") == original
    assert await warning_for(rig, "bm_daniel")
    rig.kokoro._kokoro.refuses = None
    assert await rig.say("bm_daniel") != original
    assert await warning_for(rig, "bm_daniel") is None
    rig.kokoro._kokoro.refuses = 1.2
    await rig.say("bm_daniel")
    await rig.client.delete("/tune/settings", json={"voice": "bm_daniel"})  # a reset settles it
    assert await warning_for(rig, "bm_daniel") is None
    # a speed the caller asked for is kept on the second go, and fails like today
    await rig.save("bm_daniel", {"volume_db": -6})
    resp = await rig.client.post("/synthesize", json={
        "voice": "bm_daniel", "text": "Hi.", "speed": 1.2})
    assert resp.status == 500 and rig.kokoro._kokoro.speeds[-2:] == [1.2, 1.2]
    assert await warning_for(rig, "bm_daniel") is None  # the settings were not to blame


async def test_without_saved_settings_there_is_no_second_go(rig):
    rig.model.generate = lambda **kw: rig.model.calls.append(kw) or 1 / 0
    for voice, status in ((ISO, 503), (PLAIN, 500)):
        resp = await rig.client.post("/synthesize", json={"voice": voice, "text": "Hi."})
        assert resp.status == status
        await until(lambda: not rig.designed._busy())
    assert len(rig.model.calls) == 2


async def test_a_voice_that_is_simply_broken_is_not_blamed_on_the_settings(rig):
    await rig.save(PLAIN, {"volume_db": -3})
    rig.model.generate = lambda **kw: rig.model.calls.append(kw) or 1 / 0
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    assert resp.status == 500 and len(rig.model.calls) == 2
    assert await warning_for(rig, PLAIN) is None


async def test_no_second_go_once_audio_was_sent(rig):
    await rig.save(PLAIN, {"top_k": 20})

    def breaks_off(kw):
        yield types.SimpleNamespace(sample_rate=RATE, audio=speechlike(7680))
        raise RuntimeError("late")

    rig.model._chunks = breaks_off
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    with pytest.raises(ClientPayloadError):
        await resp.read()
    await until(lambda: not rig.designed._busy())
    assert len(rig.model.calls) == 1


async def test_kokoro_has_no_second_go_once_audio_was_sent(rig, monkeypatch):
    await rig.save("bm_daniel", {"volume_db": -6})
    tries = []

    async def breaks_off(text, voice, speed, lang):
        tries.append(speed)
        yield speechlike(2400), RATE
        raise RuntimeError("late")

    monkeypatch.setattr(rig.kokoro._kokoro, "create_stream", breaks_off)
    resp = await rig.client.post("/synthesize", json={"voice": "bm_daniel", "text": "Hi."})
    with pytest.raises(ClientPayloadError):
        await resp.read()
    assert tries == [1.0]


async def test_no_second_go_once_the_client_left(rig, monkeypatch):
    await rig.save(ISO, {"top_k": 20})
    opened, stream = [], rig.isolation.stream
    monkeypatch.setattr(rig.isolation, "stream", lambda *a: opened.append(a) or stream(*a))
    gate, entered = threading.Event(), threading.Event()

    def fails_later(kw):
        entered.set()
        gate.wait(5)
        raise RuntimeError("too late")
        yield

    rig.model._chunks = fails_later
    gone = asyncio.create_task(rig.client.post("/synthesize", json={"voice": ISO, "text": "Hi."}))
    await until(entered.is_set)
    gone.cancel()
    await until(rig.designed._stop.is_set)
    gate.set()
    await until(lambda: not rig.designed._busy())
    # neither the model nor the effects were started again
    assert len(rig.model.calls) == len(opened) == 1
    assert await warning_for(rig, ISO) is None


async def test_previews_do_not_get_a_second_go(rig):
    rig.model.refuses = "temperature"
    resp = await rig.client.post("/tune/preview", json={
        "voice": PLAIN, "text": "Hi.", "settings": {"expressiveness": 0.5}})
    assert resp.status == 500 and len(rig.model.calls) == 1  # say so, do not pretend


async def test_a_failure_with_settings_changed_meanwhile_warns_about_nothing(rig):
    rig.store.save(ISO, tuning.ISOLATION, {"pace": 1.1})
    rig.store.note_failure(ISO, tuning.ISOLATION, {"pace": 0.9}, "OSError")
    assert rig.store.failed(ISO) is False


async def test_a_preview_does_not_reload_a_voice_that_failed(rig):
    loads = []

    def broken(path):
        loads.append(path)
        raise OSError("no network")

    rig.designed._load_reference = broken
    rig.designed._states[PLAIN] = "failed: no network"
    for _ in range(3):
        resp = await rig.client.post("/tune/preview", json={"voice": PLAIN, "text": "Hi."})
        assert resp.status == 503 and (await resp.json())["state"] == "failed"
    assert loads == [] and rig.designed.states()[PLAIN].startswith("failed")
    assert await rig.say(ISO)
    # asking for it, and live speech, still load it as before
    resp = await rig.client.post("/warm", json={"voice": PLAIN})
    assert (await resp.json())["state"] == "loading"
    await until(lambda: len(loads) == 1 and rig.designed.states()[PLAIN].startswith("failed"))
    resp = await rig.client.post("/synthesize", json={"voice": PLAIN, "text": "Hi."})
    assert resp.status == 503 and (await resp.json())["state"] == "loading"
    await until(lambda: len(loads) == 2)


# --------------------------------------------------------------------- the store

def test_store_round_trip_reset_and_no_file_until_a_save(tmp_path):
    path = tmp_path / "models" / "tuning.json"
    store = tuning.TuningStore(path)
    assert store.get(ISO, tuning.ISOLATION) == {} and store.warning() is None
    store.reset(ISO)
    assert not path.exists()
    assert store.save(ISO, tuning.ISOLATION, {"pace": 0.8500000000000001}) == {"pace": 0.85}
    store.save("bm_daniel", tuning.KOKORO, {"pace": 1.1})
    assert json.loads(path.read_text()) == {
        "version": 1, "voices": {ISO: {"pace": 0.85}, "bm_daniel": {"pace": 1.1}}}
    store.reset(ISO)
    again = tuning.TuningStore(path)
    assert again.get(ISO, tuning.ISOLATION) == {}
    assert again.get("bm_daniel", tuning.KOKORO) == {"pace": 1.1}


@pytest.mark.parametrize("text", [
    "{not json", "[]", '{"version": 2, "voices": {}}', '{"version": 1}', "\x00\xff"])
def test_corrupt_file_means_the_original_sound_and_is_left_alone(tmp_path, text, caplog):
    path = tmp_path / "tuning.json"
    path.write_text(text, encoding="latin-1")
    before = path.read_bytes()
    store = tuning.TuningStore(path)
    for _ in range(3):
        assert store.get(ISO, tuning.ISOLATION) == {}
    assert "original sound" in store.warning()
    assert len(caplog.records) == 1
    assert path.read_bytes() == before
    store.save(ISO, tuning.ISOLATION, {"pace": 1.1})
    assert store.warning() is None and json.loads(path.read_text())["voices"]


@pytest.mark.parametrize("bad", [
    {"pitch_cents": 9999}, {"no_such": 1}, {"pace": "fast"}, {"pace": True}, [], 5,
    {"pace": float("nan")}, {"pace": 1.1, "warmth_db": None}])
def test_one_bad_voice_entry_does_not_cost_the_others(tmp_path, bad, caplog):
    path = tmp_path / "tuning.json"
    path.write_text(json.dumps({"version": 1, "voices": {ISO: bad, "bm_daniel": {"pace": 1.1}}}))
    store = tuning.TuningStore(path)
    for _ in range(3):
        assert store.get(ISO, tuning.ISOLATION) == {}
    assert store.get("bm_daniel", tuning.KOKORO) == {"pace": 1.1}
    assert ISO in store.warning() and len(caplog.records) == 1


def test_a_failed_write_changes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "tuning.json"
    store = tuning.TuningStore(path)
    store.save(ISO, tuning.ISOLATION, {"pace": 1.1})
    before = path.read_bytes()

    def broken(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        store.save(ISO, tuning.ISOLATION, {"pace": 0.9})
    assert path.read_bytes() == before
    assert store.get(ISO, tuning.ISOLATION) == {"pace": 1.1}
    assert [p.name for p in tmp_path.iterdir()] == ["tuning.json"]


def test_saves_from_many_threads_all_land(tmp_path):
    store = tuning.TuningStore(tmp_path / "tuning.json")
    threads = [threading.Thread(target=store.save, args=(f"v{i}", tuning.KOKORO, {"pace": 1.1}))
               for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(json.loads((tmp_path / "tuning.json").read_text())["voices"]) == 20


def test_a_slow_disk_does_not_hold_up_live_speech(tmp_path, monkeypatch):
    store = tuning.TuningStore(tmp_path / "tuning.json")
    store.save(ISO, tuning.ISOLATION, {"pace": 1.1})
    syncing, go_on = threading.Event(), threading.Event()
    monkeypatch.setattr(os, "fsync", lambda _: (syncing.set(), go_on.wait(5)))
    saves = [threading.Thread(target=store.save, args=(ISO, tuning.ISOLATION, {"pace": pace}))
             for pace in (0.9, 0.8)]
    saves[0].start()
    assert syncing.wait(5)
    saves[1].start()
    read = []
    reader = threading.Thread(target=lambda: read.append(
        (store.get(ISO, tuning.ISOLATION), store.warning(), store.failed(ISO))))
    reader.start()
    reader.join(2)
    assert read == [({"pace": 1.1}, None, False)]  # still the old value: not on disk yet
    go_on.set()
    for save in saves:
        save.join(5)
    assert store.get(ISO, tuning.ISOLATION) == {"pace": 0.8}  # writers stayed in line
    assert json.loads((tmp_path / "tuning.json").read_text())["voices"][ISO] == {"pace": 0.8}


def test_the_new_file_is_on_the_disk_before_it_takes_the_name(tmp_path, monkeypatch):
    order = []
    sync, replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: order.append("sync") or sync(fd))
    monkeypatch.setattr(os, "replace", lambda *a: order.append("replace") or replace(*a))
    tuning.TuningStore(tmp_path / "tuning.json").save(ISO, tuning.ISOLATION, {"pace": 1.1})
    assert order == ["sync", "replace"]


@pytest.mark.parametrize("text", ["{not json", '{"version": 2, "voices": {"x": {"pace": 1.1}}}'])
@pytest.mark.parametrize("act", ["save", "reset"])
def test_a_file_we_could_not_use_is_kept_beside_the_new_one(tmp_path, text, act):
    path, bad = tmp_path / "tuning.json", tmp_path / "tuning.json.bad"
    path.write_text(text)
    store = tuning.TuningStore(path)
    if act == "save":
        store.save(ISO, tuning.ISOLATION, {"pace": 1.1})
    else:
        store.reset(ISO)
    assert bad.read_text() == text and json.loads(path.read_text())["version"] == 1
    path.write_text("second bad file")
    tuning.TuningStore(path).save(ISO, tuning.ISOLATION, {"pace": 0.9})
    assert bad.read_text() == text  # the first one stays
    assert tuning.TuningStore(path).get(ISO, tuning.ISOLATION) == {"pace": 0.9}
    # an ordinary save makes no copy
    bad.unlink()
    tuning.TuningStore(path).save(ISO, tuning.ISOLATION, {"pace": 0.8})
    assert not bad.exists()


@pytest.mark.parametrize("depth", [2, 900, 100000])
def test_a_deeply_nested_entry_does_not_stop_a_save(tmp_path, depth):
    path = tmp_path / "tuning.json"
    text = ('{"version": 1, "voices": {"other": {"pace": ' + "[" * depth + "]" * depth
            + '}, "bm_daniel": {"pace": 1.1}}}')
    path.write_text(text)
    store = tuning.TuningStore(path)
    assert store.get("other", tuning.KOKORO) == {} and store.warning()
    assert store.save(ISO, tuning.ISOLATION, {"pace": 0.9}) == {"pace": 0.9}
    assert store.warning() is None
    assert (tmp_path / "tuning.json.bad").read_text() == text
    voices = json.loads(path.read_text())["voices"]
    assert voices[ISO] == {"pace": 0.9} and "other" not in voices
    if depth == 2:  # the deepest one makes the whole file unreadable
        assert voices["bm_daniel"] == {"pace": 1.1}


async def test_a_disk_failure_is_reported_as_not_saved(rig, monkeypatch):
    monkeypatch.setattr(rig.store, "_write", lambda *_, **__: (_ for _ in ()).throw(OSError("full")))
    status, body = await rig.save(ISO, {"pace": 1.1})
    assert status == 500 and "nothing was changed" in body["error"]
    assert rig.store.get(ISO, tuning.ISOLATION) == {}


# --------------------------------------------------------------------- the routes

async def test_state_describes_every_voice(rig):
    await rig.save(ISO, {"pitch_cents": 50})
    state = await (await rig.client.get("/tune/state")).json()
    by_name = {v["voice"]: v for v in state["voices"]}
    assert set(by_name) == {"bm_daniel", "af_x", ISO, PLAIN}
    assert state["warning"] is None and state["can_save"] is True
    iso, plain, daniel = by_name[ISO], by_name[PLAIN], by_name["bm_daniel"]
    assert (iso["kind"], iso["state"], iso["saved"]) == ("isolation", "ready", {"pitch_cents": 50})
    assert iso["helper_can_tune"] is True and iso["warning"] is None
    # what "no value" means for the model; cloning never runs below 1.5
    assert iso["model_defaults"] == {"expressiveness": 0.9, "top_p": 1.0, "top_k": 50,
                                     "repetition_penalty": 1.5}
    assert {c["id"] for c in daniel["controls"]} == {"pace", "volume_db"}
    assert {c["id"] for c in plain["controls"]} == {
        "volume_db", "expressiveness", "top_p", "top_k", "repetition_penalty"}
    pitch = next(c for c in iso["controls"] if c["id"] == "pitch_cents")
    assert pitch == {
        "id": "pitch_cents", "label": "Pitch", "group": "voice", "unit": "cents",
        "help": "How high or low the voice sits; 100 is one piano key up.",
        "min": -400, "max": 600, "step": 10, "default": 100, "stage": "effect",
        "integer": True, "advanced": False, "needs_helper": True}
    assert not any(c["needs_helper"] for c in daniel["controls"])


def test_model_defaults_are_unknown_rather_than_wrong():
    assert tuning.model_defaults(object()) is None
    assert tuning.model_defaults(types.SimpleNamespace(generate_config=None)) is None

    class Resolves:
        def _resolve_generation_options(self, temperature, max_tokens, top_k, top_p,
                                        repetition_penalty):
            return {"temperature": 0.8, "max_tokens": 1, "top_k": 40, "top_p": 0.9,
                    "repetition_penalty": 1.7}

    assert tuning.model_defaults(Resolves()) == {
        "expressiveness": 0.8, "top_p": 0.9, "top_k": 40, "repetition_penalty": 1.7}


@pytest.mark.parametrize("settings,words", [
    ({"bogus": 1}, "unknown setting"), ({"volume_db": True}, "must be a number"),
    ({"volume_db": "loud"}, "must be a number"), ({"volume_db": 7}, "between -12 and 6"),
    ({"volume_db": 10**400}, "between"), ({"volume_db": None}, "must be a number"),
    ({"pitch_cents": 100}, "unknown setting"), ([], "JSON object")])
async def test_bad_settings_are_refused_in_words(rig, settings, words):
    for method, path in (("post", "/tune/preview"), ("put", "/tune/settings")):
        resp = await getattr(rig.client, method)(
            path, json={"voice": PLAIN, "text": "Hi.", "settings": settings})
        assert resp.status == 400 and words in (await resp.json())["error"]
    assert rig.model.calls == [] and not rig.path.exists()


async def test_non_finite_numbers_are_refused(rig):
    for value in ("NaN", "Infinity", "-Infinity"):
        resp = await rig.client.put(
            "/tune/settings", headers={"Content-Type": "application/json"},
            data=f'{{"voice": "{PLAIN}", "settings": {{"volume_db": {value}}}}}')
        assert resp.status == 400 and "finite" in (await resp.json())["error"]


@pytest.mark.parametrize("change", [
    {"voice": "nope"}, {"voice": 3}, {"text": ""}, {"text": "x" * 601}, {"text": 5},
    {"seed": -1}, {"seed": 2**32}, {"seed": 1.5}, {"seed": True}, {"settings": None}])
async def test_bad_previews_are_refused(rig, change):
    body = {"voice": PLAIN, "text": "Hi."} | change
    resp = await rig.client.post("/tune/preview", json=body)
    assert resp.status == 400 and (await resp.json())["ok"] is False
    assert rig.model.calls == []


async def test_preview_of_a_voice_that_is_not_loaded_starts_loading_it(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    rig.client = await serve(rig.engine)
    try:
        state = await (await rig.client.get("/tune/state")).json()
        iso = next(v for v in state["voices"] if v["voice"] == ISO)
        assert (iso["state"], iso["helper_can_tune"], iso["model_defaults"]) == ("cold", None, None)
        resp = await rig.client.post("/tune/preview", json={"voice": ISO, "text": "Hi."})
        assert resp.status == 503 and (await resp.json())["state"] == "loading"
        await until(lambda: rig.designed.states()[ISO] == "ready")
    finally:
        await rig.stop()


async def test_the_preview_sentence_never_reaches_the_log(rig, caplog):
    caplog.set_level("DEBUG")

    def explode(**_):
        raise RuntimeError("could not say PRIVATE_SENTENCE")

    rig.model.generate = explode
    resp = await rig.client.post("/tune/preview", json={"voice": PLAIN, "text": "PRIVATE_SENTENCE"})
    assert resp.status == 500 and "PRIVATE" not in await resp.text()
    assert "PRIVATE" not in caplog.text


async def test_an_engine_without_tuning_offers_nothing_and_still_speaks():
    class Plain:
        name = "plain"

        def voices(self):
            return ["bm_a"]

        async def stream(self, text, voice, speed):
            assert speed == 1.0  # not None: older engines know nothing of saved pace
            yield b"\x01\x00"

    client = await serve(Plain())
    try:
        state = await (await client.get("/tune/state")).json()
        assert state["voices"] == [] and state["can_save"] is False
        assert (await client.put("/tune/settings", json={"voice": "bm_a", "settings": {}})).status == 400
        resp = await client.post("/synthesize", json={"voice": "bm_a", "text": "Hi."})
        assert await resp.read() == b"\x01\x00"
    finally:
        await client.close()


# ---------------------------------------------------------------------- the guard

async def ask(rig, headers, method="POST", path="/synthesize", data=None):
    body = data or json.dumps({"voice": "bm_daniel", "text": "Hi.", "settings": {}})
    async with rig.client.request(method, path, data=body, headers=headers) as resp:
        return resp.status


async def test_a_web_page_on_another_site_cannot_make_him_speak(rig):
    """This request returned audio before the guard existed."""
    own = f"http://127.0.0.1:{rig.client.port}"
    text = {"Content-Type": "text/plain"}
    assert await ask(rig, text) == 200  # curl without headers still works
    assert await ask(rig, text | {"Origin": "https://evil.example"}) == 403
    assert await ask(rig, text | {"Origin": "null"}) == 403
    assert await ask(rig, text | {"Origin": "http://127.0.0.1:1"}) == 403  # another local port
    assert await ask(rig, text | {"Origin": own.replace("http", "https")}) == 403
    assert await ask(rig, text | {"Origin": own}) == 200
    for site, status in (("cross-site", 403), ("same-site", 403), ("same-origin", 200), ("none", 200)):
        assert await ask(rig, text | {"Sec-Fetch-Site": site}) == status
    assert len(rig.kokoro._kokoro.speeds) == 4


@pytest.mark.parametrize("host,status", [
    ("127.0.0.1", 200), ("127.0.0.1:9999", 200), ("LocalHost:7863", 200), ("[::1]:7863", 200),
    ("evil.example", 403), ("evil.example:7863", 403), ("127.0.0.1.evil.example", 403),
    ("localhost.evil.example:7863", 403), ("192.168.1.5:7863", 403), ("127.0.0.1:", 403)])
async def test_only_this_machines_names_are_answered(rig, host, status):
    for method, path in (("GET", "/health"), ("GET", "/tune/state"), ("POST", "/synthesize")):
        assert await ask(rig, {"Host": host}, method, path) == status, path


async def test_tuning_writes_need_a_json_request(rig):
    json_type = {"Content-Type": "application/json"}
    for method, path in (("POST", "/tune/preview"), ("PUT", "/tune/settings"),
                         ("DELETE", "/tune/settings")):
        assert await ask(rig, {"Content-Type": "text/plain"}, method, path) == 415
        assert await ask(rig, json_type | {"Origin": "https://evil.example"}, method, path) == 403
        assert await ask(rig, json_type, method, path) == 200


# ------------------------------------------------------------- start and set-up

def test_the_service_starts_with_one_settings_file_for_both_engines(tmp_path, monkeypatch):
    home = tmp_path / "designed" / "iso"
    home.mkdir(parents=True)
    (home / "reference.wav").write_bytes(b"RIFF")
    (home / "voice.json").write_text(json.dumps({
        "voice": ISO, "ref_audio": "reference.wav", "ref_text": "hello",
        "reference_sha256": hashlib.sha256(b"RIFF").hexdigest()}))
    for name in (ms.MODEL_FILE, ms.VOICES_FILE):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setenv("MORTIMER_SPEECH_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("MORTIMER_SPEECH_DESIGNED_DIR", str(tmp_path / "designed"))
    monkeypatch.setitem(sys.modules, "kokoro_onnx", types.SimpleNamespace(Kokoro=FakeKokoroLib))
    assert ms.TUNING_FILE == SERVICE / "models" / "tuning.json"
    monkeypatch.setattr(ms, "TUNING_FILE", tmp_path / "tuning.json")
    apps = []
    monkeypatch.setattr(ms.web, "run_app", lambda app, **_: apps.append(app))
    assert ms.main([]) == 0
    engine = apps[0][ms.ENGINE_KEY]
    try:
        store = engine.store
        assert store is engine._kokoro.store is engine._designed.store
        store.save("bm_daniel", tuning.KOKORO, {"pace": 1.1})
        assert (tmp_path / "tuning.json").exists()
    finally:
        engine.shutdown()


@pytest.mark.parametrize("answer,replaced", [("tune-1", True), ("something else", False), ("", False)])
def test_setup_keeps_the_old_helper_unless_the_new_one_answers(tmp_path, answer, replaced):
    """The real setup.sh with a stand-in compiler."""
    work, tools = tmp_path / "service", tmp_path / "tools"
    (work / ".venv" / "bin").mkdir(parents=True)
    tools.mkdir()
    for name in ("setup.sh", "full_isolation_pitch.swift"):
        (work / name).write_text((SERVICE / name).read_text())
    helper = work / ".venv" / "bin" / "mortimer-full-isolation-pitch"
    helper.write_text("the old helper")
    (work / ".venv" / "bin" / "python").write_text("#!/bin/sh\n")
    (work / ".venv" / "bin" / "python").chmod(0o755)
    built = f"#!/bin/sh\n[ \"$1\" = --capabilities ] && echo '{answer}'\n"
    (tools / "built").write_text(built)
    (tools / "xcrun").write_text(  # xcrun swiftc -O source -o target
        f'#!/bin/sh\nfor target; do :; done\ncp {tools}/built "$target"\nchmod +x "$target"\n')
    (tools / "xcrun").chmod(0o755)
    run = subprocess.run(["bash", str(work / "setup.sh"), "--pitch-helper"],
                         env={"PATH": f"{tools}:/usr/bin:/bin"}, capture_output=True, text=True)
    assert (run.returncode == 0) is replaced, run.stderr
    assert helper.read_text() == (built if replaced else "the old helper")
    assert sorted(p.name for p in helper.parent.iterdir()) == [
        "mortimer-full-isolation-pitch", "python"]  # nothing left behind
