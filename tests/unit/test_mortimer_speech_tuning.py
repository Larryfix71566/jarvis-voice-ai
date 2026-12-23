"""WS-44 voice tuning tab: the speech service's settings file, routes and
Kokoro post chain, with fake engines (no Kokoro, no model files)."""
from __future__ import annotations

import importlib.util
import json
import logging
import os
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")
np = pytest.importorskip("numpy")
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

PATH = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech" / "mortimer_speech.py"
spec = importlib.util.spec_from_file_location("mortimer_speech_tuning_tests", PATH)
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)
tn = ms.tuning
SR = 24000


def sine(freq, secs=1.0, amp=0.5):
    t = np.arange(int(SR * secs)) / SR
    return amp * np.sin(2 * np.pi * freq * t)


def pcm(x):
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


def samples(b):
    return np.frombuffer(b, dtype="<i2").astype(np.float64) / 32767.0


def peak_freq(x):
    x = x[200:-200]
    f = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.argmax(f) * SR / len(x)


def level_db(x, freq):
    """Amplitude of the steady part of a sine, in dB re 1.0."""
    x = x[len(x) // 4: -len(x) // 4]
    return 20 * np.log10(np.sqrt(2) * np.sqrt(np.mean(x ** 2)))


class FakeEngine:
    name = "fake"

    def __init__(self, chunks=None, voices=("bm_a", "bf_b", "bm_c")):
        self.chunks = chunks if chunks is not None else [b"\x01\x00" * 10, b"\x02\x00" * 10]
        self._voices = list(voices)
        self.calls = []

    def voices(self):
        return list(self._voices)

    async def stream(self, text, voice, speed):
        self.calls.append((text, voice, speed))
        for c in self.chunks:
            yield c


class BlendEngine(FakeEngine):
    supports_blend = True

    async def stream(self, text, voice, speed, blend=None):
        self.calls.append((text, voice, speed, blend))
        for c in self.chunks:
            yield c


async def client(engine, store):
    c = TestClient(TestServer(ms.make_app(engine, tuning_store=store)))
    await c.start_server()
    return c


@pytest.fixture
def store(tmp_path):
    return tn.TuningStore(tmp_path / "models" / "tuning.json")


# ------------------------------------------------------------ settings file

def test_missing_file_is_empty_and_default_path_is_models_tuning_json(store, monkeypatch):
    assert store.get("bm_a") == {} and store.all() == {} and store.error is None
    monkeypatch.delenv("MORTIMER_SPEECH_TUNING_FILE", raising=False)
    assert tn.tuning_path() == PATH.parent / "models" / "tuning.json"
    monkeypatch.setenv("MORTIMER_SPEECH_TUNING_FILE", "/tmp/x.json")
    assert tn.tuning_path() == Path("/tmp/x.json")


def test_put_writes_atomically_and_keeps_other_entries(store):
    store.put("bm_a", {"speed": 0.9})
    store.put("bf_b", {"gain_db": -3.0})
    data = json.loads(store.path.read_text())
    assert data == {"version": 1, "voices": {"bm_a": {"speed": 0.9}, "bf_b": {"gain_db": -3.0}}}
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["tuning.json"]  # no temp left
    assert store.get("bm_a") == {"speed": 0.9}


def test_put_failure_leaves_the_old_file_and_no_temp(store, monkeypatch):
    store.put("bm_a", {"speed": 0.9})

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(tn.os, "replace", boom)
    with pytest.raises(OSError):
        store.put("bm_a", {"speed": 1.5})
    assert json.loads(store.path.read_text())["voices"]["bm_a"] == {"speed": 0.9}
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["tuning.json"]


def test_reload_on_mtime_change(store):
    store.put("bm_a", {"speed": 0.9})
    assert store.get("bm_a") == {"speed": 0.9}
    store.path.write_text(json.dumps({"version": 1, "voices": {"bm_a": {"speed": 1.25}}}))
    st = store.path.stat()
    os.utime(store.path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    assert store.get("bm_a") == {"speed": 1.25}
    store.path.unlink()
    assert store.get("bm_a") == {}


def test_invalid_file_is_ignored_and_logged_once(store, caplog):
    store.path.parent.mkdir(parents=True)
    store.path.write_text("{not json")
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert store.get("bm_a") == {}
    assert sum("ignored" in r.getMessage() for r in caplog.records) == 1
    assert store.error and store.error.startswith("ignored")


def test_bad_entry_is_ignored_but_others_load_and_survive_a_save(store, caplog):
    store.path.parent.mkdir(parents=True)
    store.path.write_text(json.dumps({"version": 1, "voices": {
        "bm_a": {"speed": 9},                      # out of range
        "bf_b": {"gain_db": -2},
        "designed:jarvis": {"pitch_cents": 100},   # not tunable yet
    }}))
    with caplog.at_level(logging.WARNING):
        assert store.all() == {"bf_b": {"gain_db": -2.0}}
    assert "bm_a" in (store.error or "")
    store.put("bm_c", {"speed": 1.1})
    raw = json.loads(store.path.read_text())["voices"]
    assert raw["bm_a"] == {"speed": 9} and raw["designed:jarvis"] == {"pitch_cents": 100}


@pytest.mark.parametrize("entry, msg", [
    ([], "JSON object"),
    ({"loud": 1}, "unknown setting"),
    ({"speed": "fast"}, "number"),
    ({"speed": True}, "number"),
    ({"speed": 0.4}, "between"),
    ({"pitch_cents": 401}, "between"),
    ({"body_db": -12.5}, "between"),
    ({"gain_db": 6.5}, "between"),
    ({"blend": "bm_a"}, "list"),
    ({"blend": [{"voice": "bm_a", "weight": 0.5}] * 4}, "at most 3"),
    ({"blend": [{"voice": "bm_zz", "weight": 0.5}]}, "unknown blend voice"),
    ({"blend": [{"voice": "designed:jarvis", "weight": 0.5}]}, "Kokoro"),
    ({"blend": [{"voice": "bm_a", "weight": 0.5}, {"voice": "bm_a", "weight": 0.5}]}, "twice"),
    ({"blend": [{"voice": "bm_a", "weight": 1.5}]}, "between 0 and 1"),
    ({"blend": [{"voice": "bm_a", "weight": 0}]}, "more than zero"),
])
def test_validation_messages(entry, msg):
    with pytest.raises(tn.TuningError, match=msg):
        tn.validate_entry(entry, kokoro_voices=["bm_a", "bf_b"])


def test_blend_refused_when_engine_cannot_blend_and_empty_blend_is_fine():
    with pytest.raises(tn.TuningError, match="isn't available"):
        tn.validate_entry({"blend": [{"voice": "bm_a", "weight": 1}]}, blend_available=False)
    assert tn.validate_entry({"blend": []}, blend_available=False) == {"blend": []}


def test_normalised_blend():
    b = [{"voice": "bm_a", "weight": 0.7}, {"voice": "bf_b", "weight": 0.7}, {"voice": "bm_c", "weight": 0.0}]
    assert tn.normalised_blend("bm_a", b) == [("bm_a", 0.5), ("bf_b", 0.5)]
    assert tn.normalised_blend("bm_a", [{"voice": "bm_a", "weight": 0.3}]) is None
    assert tn.normalised_blend("bm_a", []) is None
    assert tn.normalised_blend("bm_a", b, known=["bm_a"]) is None   # bf_b vanished


def test_merge_precedence():
    eff = tn.merge({"speed": 0.8, "gain_db": -3.0}, {"speed": 1.2})
    assert eff["speed"] == 1.2 and eff["gain_db"] == -3.0 and eff["pitch_cents"] == 0.0
    assert tn.merge({}, None) == tn.defaults()


# ------------------------------------------------------------------ routes

async def test_default_path_is_byte_identical_with_no_settings_file(store):
    eng = FakeEngine()
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "Hi.", "voice": "bm_a"})
        assert await r.read() == b"\x01\x00" * 10 + b"\x02\x00" * 10
        assert eng.calls == [("Hi.", "bm_a", 1.0)]          # same call as before tuning
        r = await c.post("/synthesize", json={"text": "Hi.", "voice": "bm_a", "speed": 0.7})
        assert eng.calls[-1] == ("Hi.", "bm_a", 0.7)
    finally:
        await c.close()


async def test_real_pcm_passes_untouched_when_settings_are_all_default(store):
    audio = pcm(sine(300, 0.5))
    eng = FakeEngine(chunks=[audio[:9999 * 2], audio[9999 * 2:]])
    store.put("bm_a", {"speed": 1.0, "gain_db": 0.0, "pitch_cents": 0.0, "blend": []})
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "Hi.", "voice": "bm_a"})
        assert await r.read() == audio
    finally:
        await c.close()


async def test_saved_settings_apply_and_override_precedence(store):
    eng = FakeEngine()
    c = await client(eng, store)
    try:
        r = await c.put("/tuning/bm_a", json={"speed": 0.8})
        assert r.status == 200 and (await r.json())["saved"] == {"speed": 0.8}
        await c.post("/synthesize", json={"text": "x", "voice": "bm_a"})
        assert eng.calls[-1][2] == 0.8                               # saved
        await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "speed": 0.9})
        assert eng.calls[-1][2] == 0.9                               # explicit speed
        await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "speed": 0.9,
                                          "tune": {"speed": 1.2}})
        assert eng.calls[-1][2] == 1.2                               # tune wins
        await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "tune": {"gain_db": -6}})
        assert eng.calls[-1][2] == 0.8                               # absent field -> saved
        await c.post("/synthesize", json={"text": "x", "voice": "bf_b"})
        assert eng.calls[-1][2] == 1.0                               # other voice -> default
    finally:
        await c.close()


async def test_tune_applies_to_one_request_only_and_gain_changes_the_audio(store):
    audio = pcm(sine(300, 0.3, amp=0.25))
    eng = FakeEngine(chunks=[audio])
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "tune": {"gain_db": 6.0}})
        louder = samples(await r.read())
        assert len(louder) == len(audio) // 2
        assert abs(level_db(louder, 300) - level_db(samples(audio), 300) - 6.0) < 0.05
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a"})
        assert await r.read() == audio
    finally:
        await c.close()


@pytest.mark.parametrize("tune", [{"speed": 9}, {"nope": 1}, "fast", [1],
                                  {"blend": [{"voice": "bm_a", "weight": 1}]}])
async def test_bad_tune_is_400_and_never_reaches_the_engine(store, tune):
    eng = FakeEngine()    # cannot blend
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "tune": tune})
        assert r.status == 400 and (await r.json())["error"].startswith("tune:")
        assert eng.calls == []
    finally:
        await c.close()


async def test_designed_voice_refuses_tune_but_plays_without_one(store):
    eng = FakeEngine(voices=("bm_a", "designed:jarvis"))
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "designed:jarvis",
                                              "tune": {"pitch_cents": 50}})
        assert r.status == 400 and "not tunable yet" in (await r.json())["error"]
        r = await c.post("/synthesize", json={"text": "x", "voice": "designed:jarvis", "tune": {}})
        assert r.status == 200
        assert eng.calls == [("x", "designed:jarvis", 1.0)]
    finally:
        await c.close()


async def test_blend_reaches_the_engine_normalised_and_trivial_blend_does_not(store):
    eng = BlendEngine()
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "tune": {"blend": [
            {"voice": "bm_a", "weight": 0.6}, {"voice": "bm_c", "weight": 0.2}]}})
        assert r.status == 200
        blend = eng.calls[-1][3]
        assert [n for n, _ in blend] == ["bm_a", "bm_c"]
        assert [round(w, 6) for _, w in blend] == [0.75, 0.25]
        await c.post("/synthesize", json={"text": "x", "voice": "bm_a",
                                          "tune": {"blend": [{"voice": "bm_a", "weight": 1}]}})
        assert eng.calls[-1] == ("x", "bm_a", 1.0, None)
    finally:
        await c.close()


async def test_saved_blend_is_ignored_when_engine_cannot_blend(store):
    store.put("bm_a", {"blend": [{"voice": "bm_c", "weight": 1.0}], "speed": 0.9})
    eng = FakeEngine()
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a"})
        assert r.status == 200 and eng.calls == [("x", "bm_a", 0.9)]
    finally:
        await c.close()


async def test_get_tuning_describes_voices_ranges_and_saved(store):
    store.put("bm_a", {"speed": 0.9})
    c = await client(BlendEngine(voices=("bm_a", "bf_b", "designed:jarvis")), store)
    try:
        body = await (await c.get("/tuning")).json()
        assert body["ok"] and body["sample_rate"] == 24000
        assert body["saved"] == {"bm_a": {"speed": 0.9}}
        assert body["defaults"]["speed"] == 1.0 and body["defaults"]["blend"] == []
        assert body["ranges"]["pitch_cents"]["min"] == -400 and body["ranges"]["gain_db"]["max"] == 6
        assert "formants" in body["notes"]["pitch_cents"]
        rows = {r["voice"]: r for r in body["voices"]}
        assert rows["bm_a"]["tunable"] and "blend" in rows["bm_a"]["knobs"]
        assert rows["designed:jarvis"] == {"voice": "designed:jarvis", "engine": "designed",
                                           "tunable": False, "knobs": [],
                                           "note": "Jarvis's pitch and tone aren't adjustable yet"}
        assert body["blend"]["available"] and body["blend"]["voices"] == ["bm_a", "bf_b"]
    finally:
        await c.close()
    c = await client(FakeEngine(), store)
    try:
        body = await (await c.get("/tuning")).json()
        assert not body["blend"]["available"] and body["blend"]["reason"]
        assert "blend" not in body["voices"][0]["knobs"]
    finally:
        await c.close()


async def test_put_refuses_origin_unknown_designed_and_bad_bodies(store):
    c = await client(FakeEngine(voices=("bm_a", "designed:jarvis")), store)
    try:
        r = await c.put("/tuning/bm_a", json={"speed": 0.9}, headers={"Origin": "https://evil.example"})
        assert r.status == 403
        r = await c.put("/tuning/bm_a", json={"speed": 0.9}, headers={"Origin": "http://127.0.0.1:7863"})
        assert r.status == 403
        assert not store.path.exists()
        r = await c.put("/tuning/bm_zz", json={"speed": 0.9})
        assert r.status == 400 and "unknown voice" in (await r.json())["error"]
        r = await c.put("/tuning/designed:jarvis", json={"pitch_cents": 50})
        assert r.status == 400 and "not tunable yet" in (await r.json())["error"]
        r = await c.put("/tuning/bm_a", json={"speed": 3})
        assert r.status == 400
        r = await c.put("/tuning/bm_a", data=b"{nope")
        assert r.status == 400
        assert not store.path.exists()
        r = await c.put("/tuning/bm_a", json={})
        assert r.status == 200 and json.loads(store.path.read_text())["voices"] == {"bm_a": {}}
    finally:
        await c.close()


async def test_a_save_reaches_the_next_bot_request_without_restart(store):
    """The bot sends only {text, voice}; a save is heard on its next sentence."""
    eng = FakeEngine()
    c = await client(eng, store)
    try:
        await c.post("/synthesize", json={"text": "one", "voice": "bm_a"})
        await c.put("/tuning/bm_a", json={"speed": 1.15})
        await c.post("/synthesize", json={"text": "two", "voice": "bm_a"})
        assert [call[2] for call in eng.calls] == [1.0, 1.15]
    finally:
        await c.close()


async def test_pitch_through_http_compensates_speed_and_shifts_frequency(store):
    audio = pcm(sine(440, 1.0))
    third = len(audio) // 3 // 2 * 2
    eng = FakeEngine(chunks=[audio[:third], audio[third:2 * third], audio[2 * third:]])
    c = await client(eng, store)
    try:
        r = await c.post("/synthesize", json={"text": "x", "voice": "bm_a", "tune": {"pitch_cents": 400}})
        out = samples(await r.read())
        ratio = 2 ** (400 / 1200)
        assert eng.calls[-1][2] == pytest.approx(1.0 / ratio)
        assert len(out) == int(np.ceil(SR / ratio))
        assert peak_freq(out) == pytest.approx(440 * ratio, abs=2.0)
    finally:
        await c.close()


# --------------------------------------------------------------------- DSP

def test_plan_speed_math():
    assert tn.plan_speed(1.0, 0.0) == (1.0, 1.0)
    s, r = tn.plan_speed(1.0, 400)
    assert r == pytest.approx(2 ** (1 / 3)) and s == pytest.approx(1 / r)
    s, r = tn.plan_speed(0.9, -300)
    assert s == pytest.approx(0.9 / r) and r < 1
    assert tn.plan_speed(0.5, 400)[0] == 0.5     # clamped low
    assert tn.plan_speed(2.0, -400)[0] == 2.0    # clamped high


def test_needs_post_only_for_post_knobs():
    assert not tn.needs_post(tn.merge({"speed": 0.7, "blend": [{"voice": "a", "weight": 1}]}, None))
    for key in tn.POST_KEYS:
        assert tn.needs_post({key: 0.5})


def test_unity_chain_is_identity_within_one_lsb():
    audio = pcm(sine(200, 0.5, amp=0.8))
    chain = tn.PostChain(tn.defaults())
    out = chain.process(audio) + chain.finish()
    diff = np.abs(np.frombuffer(out, "<i2").astype(int) - np.frombuffer(audio, "<i2").astype(int))
    assert len(out) == len(audio) and diff.max() <= 1


def test_zero_gain_eq_impulse_is_a_delta():
    h = tn.eq_impulse((0.0, 0.0, 0.0, 0.0))
    assert h[0] == 1.0 and not h[1:].any()


@pytest.mark.parametrize("gain", [-12.0, -6.0, 3.0, 6.0])
def test_gain_math(gain):
    x = sine(500, 0.3, amp=0.1)
    out = samples(tn.PostChain({"gain_db": gain}).process(pcm(x)))
    assert level_db(out, 500) - level_db(x, 500) == pytest.approx(gain, abs=0.02)


@pytest.mark.parametrize("key, freq", [("body_db", 60), ("mud_db", 360), ("presence_db", 2850), ("air_db", 5300)])
def test_each_band_boosts_its_own_frequency_and_leaves_far_ones(key, freq):
    far = 5000 if freq < 1000 else 100
    for f, expect in ((freq, 6.0), (far, 0.0)):
        x = sine(f, 0.5, amp=0.1)
        out = samples(tn.PostChain({key: 6.0}).process(pcm(x)))
        assert level_db(out, f) - level_db(x, f) == pytest.approx(expect, abs=0.6), (key, f)


def test_fir_tail_is_negligible_at_the_extremes():
    for gains in ((12.0, -12.0, 12.0, 12.0), (-12.0, 12.0, -12.0, -12.0)):
        long = tn.eq_impulse(gains, taps=16384)
        assert np.abs(long[tn.FIR_TAPS:]).max() < 1e-9


def test_filter_state_carries_across_chunks():
    x = sine(330, 1.0, amp=0.3) + sine(3000, 1.0, amp=0.1)
    audio = pcm(x)
    settings = {"pitch_cents": -250, "body_db": 4, "mud_db": -3, "presence_db": 5, "air_db": 2, "gain_db": 2}
    whole = tn.PostChain(settings)
    ref = whole.process(audio) + whole.finish()
    chunked = tn.PostChain(settings)
    out = b""
    # odd byte boundaries, a tiny chunk and an empty one
    for a, b in ((0, 1001), (1001, 1003), (1003, 1003), (1003, 20001), (20001, len(audio))):
        out += chunked.process(audio[a:b])
    out += chunked.finish()
    assert len(out) == len(ref)
    d = np.abs(np.frombuffer(out, "<i2").astype(int) - np.frombuffer(ref, "<i2").astype(int))
    assert d.max() <= 1


def test_overlap_add_matches_full_convolution():
    rng = np.random.default_rng(1)
    x = rng.standard_normal(9000)
    h = tn.eq_impulse((6.0, -4.0, 3.0, 5.0))
    fir = tn.OverlapAddFIR(h)
    out = np.concatenate([fir.process(x[a:b]) for a, b in ((0, 10), (10, 5000), (5000, 9000))])
    assert np.allclose(out, np.convolve(x, h)[:9000], atol=1e-9)


def test_soft_limit_bounds_boosts_and_never_wraps():
    x = sine(150, 0.2, amp=1.0)
    boosted = np.frombuffer(tn.PostChain({"gain_db": 6.0, "body_db": 12.0}).process(pcm(x)), "<i2")
    assert np.abs(boosted.astype(int)).max() <= 32767
    # Gain alone adds no phase shift, so any sign flip would be a wrap.
    out = np.frombuffer(tn.PostChain({"gain_db": 6.0}).process(pcm(x)), "<i2")
    assert np.abs(out.astype(int)).max() <= 32767
    src = np.frombuffer(pcm(x), "<i2")
    loud = np.abs(src) > 1000
    assert (np.sign(out[loud]) == np.sign(src[loud])).all()      # no int16 wrap-around
    y = tn.soft_limit(np.array([0.5, 0.89, 0.95, 4.0, -4.0]))
    assert y[0] == 0.5 and y[1] == 0.89 and 0.89 < y[2] < 0.95 and y[3] <= 1.0 and y[4] >= -1.0


@pytest.mark.parametrize("cents", [-400, -100, 100, 400])
def test_resampler_shifts_pitch_and_length(cents):
    r = 2 ** (cents / 1200)
    x = sine(440, 1.0)
    rs = tn.SincResampler(r)
    y = np.concatenate([rs.process(x[:5000]), rs.process(x[5000:]), rs.finish()])
    assert len(y) == int(np.ceil(len(x) / r))
    assert peak_freq(y) == pytest.approx(440 * r, abs=2.0)


def test_resampler_at_unit_step_is_identity():
    x = sine(440, 0.2)
    rs = tn.SincResampler(1.0)
    y = np.concatenate([rs.process(x), rs.finish()])
    assert np.allclose(y, x, atol=1e-9)


# ------------------------------------------------------------ Kokoro blend

class FakeKokoroLib:
    def __init__(self):
        self.voices = {"bm_a": np.full((3, 1, 4), 1.0, np.float32),
                       "bm_c": np.full((3, 1, 4), 3.0, np.float32)}
        self.calls = []

    def get_voices(self):
        return sorted(self.voices)

    def get_voice_style(self, name):
        return self.voices[name]

    async def create_stream(self, text, voice, speed, lang):
        self.calls.append((voice, speed, lang))
        yield np.zeros(4, np.float32), 24000


async def test_kokoro_engine_passes_a_name_or_a_weighted_style():
    eng = ms.KokoroEngine.__new__(ms.KokoroEngine)
    eng._np = np
    eng._kokoro = FakeKokoroLib()
    eng._styles = {}
    eng.supports_blend = True
    [c async for c in eng.stream("x", "bm_a", 1.0)]
    assert eng._kokoro.calls[-1] == ("bm_a", 1.0, "en-gb")
    [c async for c in eng.stream("x", "bm_a", 0.9, blend=[("bm_a", 0.75), ("bm_c", 0.25)])]
    style, speed, lang = eng._kokoro.calls[-1]
    assert isinstance(style, np.ndarray) and style.dtype == np.float32 and style.shape == (3, 1, 4)
    assert np.allclose(style, 1.5) and speed == 0.9 and lang == "en-gb"


def test_combined_engine_forwards_blend_only_to_kokoro():
    class K:
        name = "k"
        supports_blend = True

        def __init__(self):
            self.calls = []

        def voices(self):
            return ["bm_a"]

        def stream(self, text, voice, speed, blend=None):
            self.calls.append(blend)
            return "kokoro-gen"

    class D:
        def voices(self):
            return []

    k = K()
    comb = ms.CombinedEngine(k, D())
    assert comb.supports_blend
    assert comb.stream("x", "bm_a", 1.0, blend=[("bm_a", 1.0)]) == "kokoro-gen"
    assert comb.stream("x", "bm_a", 1.0) == "kokoro-gen"
    assert k.calls == [[("bm_a", 1.0)], None]
