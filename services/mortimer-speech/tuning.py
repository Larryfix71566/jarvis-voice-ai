"""Saved voice settings and the Kokoro post chain (WS-44, voice tuning tab).

Three pieces, all pure enough to test without Kokoro:

* ``TuningStore``: one JSON file of per-voice settings, keyed by the voice id
  the bot sends (``bm_daniel``). Written atomically (temp file + os.replace),
  re-read when its mtime changes, and ignored (logged once) when unreadable.
  No file means today's sound exactly: speed 1.0, no blend, no DSP.
* ``plan_speed``: pitch for Kokoro is "tape-style" resampling, so the engine
  is asked for a compensating speed and the resampler restores the duration.
* ``PostChain``: pitch resampler, four EQ bands, output gain and a soft
  limiter, run on the int16 chunks the engine streams, with filter state
  carried from one chunk to the next.

numpy only. scipy is not in this service's base requirements, so the
biquads are turned into one FIR (their impulse response, computed once per
setting) and applied with FFT overlap-add, and the resampler is a windowed
sinc written out in numpy.

Designed voices ("Jarvis") have their own table, ``DESIGNED_KNOBS``, with
absolute values whose defaults are today's sound. ``designed_settings`` keeps
only the values that differ from those defaults, so a voice with nothing saved
(or with every slider where it started) takes exactly the code path it took
before tuning existed. The values reach three places: the Qwen3-TTS
``generate()`` call (sampling), the Full Isolation chain's EQ bands and pitch
helper (``isolation_params``), and the output level (``designed_pcm``).
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("mortimer_speech.tuning")

SAMPLE_RATE = 24000
FILE_VERSION = 1
MAX_BLEND = 3
DESIGNED_PREFIX = "designed:"
DESIGNED_NOTE = "This designed voice isn't adjustable with this speech service"
DESIGNED_LOADING_NOTE = ("This voice is still loading ({state}); its sliders appear once it "
                         "is ready. Press Revert to check again.")
HELPER_TOO_OLD = ("Pace, pitch and pitch smoothing need the rebuilt pitch helper: run "
                  "setup.sh --pitch-helper, then restart the speech service.")
SAVED_FAILED = ("Mortimer couldn't speak with the settings saved for this voice, so he used "
                "its original sound. Change them and save again.")

HERE = Path(__file__).resolve().parent
DEFAULT_TUNING_FILE = HERE / "models" / "tuning.json"

# Engine speed limits (kokoro-onnx refuses anything outside 0.5 to 2.0).
ENGINE_MIN_SPEED, ENGINE_MAX_SPEED = 0.5, 2.0

# key -> (label, min, max, step, default, unit). The app draws its sliders
# from GET /tuning, so these are the only copy of the ranges.
NUMERIC_KNOBS: dict[str, tuple[str, float, float, float, float, str]] = {
    "speed": ("Speed", 0.5, 2.0, 0.01, 1.0, "x"),
    "pitch_cents": ("Pitch", -400.0, 400.0, 5.0, 0.0, "cents"),
    "body_db": ("Body", -12.0, 12.0, 0.5, 0.0, "dB"),
    "mud_db": ("Mud", -12.0, 12.0, 0.5, 0.0, "dB"),
    "presence_db": ("Presence", -12.0, 12.0, 0.5, 0.0, "dB"),
    "air_db": ("Air", -12.0, 12.0, 0.5, 0.0, "dB"),
    "gain_db": ("Gain", -12.0, 6.0, 0.5, 0.0, "dB"),
}
KNOB_ORDER = ["blend", "speed", "pitch_cents", "body_db", "mud_db", "presence_db", "air_db", "gain_db"]
POST_KEYS = ("pitch_cents", "body_db", "mud_db", "presence_db", "air_db", "gain_db")

# The EQ bands: (kind, centre Hz, Q). Centres follow the Full Isolation
# chain's bands (full_isolation.py), so the two voices speak the same words.
BANDS: dict[str, tuple[str, float, float]] = {
    "body_db": ("lowshelf", 220.0, 0.707),
    "mud_db": ("peaking", 360.0, 0.85),
    "presence_db": ("peaking", 2850.0, 0.9),
    "air_db": ("peaking", 5300.0, 1.1),
}

NOTES = {
    "pitch_cents": ("Tape-style: the voice is resampled, so its formants move with the pitch. "
                    "Speed is compensated so the length stays the same while the engine's "
                    "speed stays within 0.5 to 2.0."),
    "body_db": "Low shelf at 220 Hz: chest and warmth.",
    "mud_db": "Peak at 360 Hz: cut it to clear a boxy sound.",
    "presence_db": "Peak at 2.85 kHz: articulation and forwardness.",
    "air_db": "Peak at 5.3 kHz: breath and sparkle.",
    "gain_db": "Output level. A soft limiter keeps boosts from clipping.",
    "blend": "Mixes up to three Kokoro voices' style vectors; weights are normalised.",
    "speed": "Pace. Kokoro changes timing in the model, so pitch stays put.",
}


class TuningError(ValueError):
    """A settings entry that fails validation; the message is user-facing."""


def tuning_path() -> Path:
    return Path(os.environ.get("MORTIMER_SPEECH_TUNING_FILE", str(DEFAULT_TUNING_FILE)))


def defaults() -> dict[str, Any]:
    out: dict[str, Any] = {k: v[4] for k, v in NUMERIC_KNOBS.items()}
    out["blend"] = []
    return out


def ranges() -> dict[str, dict[str, Any]]:
    return {k: {"label": v[0], "min": v[1], "max": v[2], "step": v[3], "default": v[4], "unit": v[5]}
            for k, v in NUMERIC_KNOBS.items()}


def validate_entry(entry: Any, *, kokoro_voices: list[str] | None = None,
                   blend_available: bool = True) -> dict[str, Any]:
    """Return a clean copy of one voice entry (only the keys given), or raise.

    ``kokoro_voices`` None skips the blend-name check (used when loading the
    file, where the engine's list may differ; names are checked at use).
    """
    if not isinstance(entry, dict):
        raise TuningError("settings must be a JSON object")
    unknown = sorted(set(entry) - set(NUMERIC_KNOBS) - {"blend"})
    if unknown:
        raise TuningError(f"unknown setting(s): {', '.join(unknown)}")
    out: dict[str, Any] = {}
    for key, (label, lo, hi, _step, _default, _unit) in NUMERIC_KNOBS.items():
        if key not in entry:
            continue
        value = entry[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise TuningError(f"{key} must be a number")
        if not lo <= float(value) <= hi:
            raise TuningError(f"{key} must be between {lo:g} and {hi:g}")
        out[key] = float(value)
    if "blend" in entry:
        out["blend"] = _validate_blend(entry["blend"], kokoro_voices, blend_available)
    return out


def _validate_blend(blend: Any, kokoro_voices: list[str] | None, available: bool) -> list[dict[str, Any]]:
    if not isinstance(blend, list):
        raise TuningError("blend must be a list of {voice, weight}")
    if not blend:
        return []
    if not available:
        raise TuningError("voice blending isn't available with this Kokoro install")
    if len(blend) > MAX_BLEND:
        raise TuningError(f"blend takes at most {MAX_BLEND} voices")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in blend:
        if not isinstance(item, dict) or set(item) - {"voice", "weight"}:
            raise TuningError("each blend entry must be {voice, weight}")
        name, weight = item.get("voice"), item.get("weight")
        if not isinstance(name, str) or not name:
            raise TuningError("each blend entry needs a voice")
        if name.startswith(DESIGNED_PREFIX):
            raise TuningError("only Kokoro voices can be blended")
        if kokoro_voices is not None and name not in kokoro_voices:
            raise TuningError(f"unknown blend voice {name!r}")
        if name in seen:
            raise TuningError(f"blend lists {name!r} twice")
        seen.add(name)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight):
            raise TuningError("blend weights must be numbers")
        if not 0.0 <= float(weight) <= 1.0:
            raise TuningError("blend weights must be between 0 and 1")
        out.append({"voice": name, "weight": float(weight)})
    if sum(e["weight"] for e in out) <= 0.0:
        raise TuningError("blend weights must add up to more than zero")
    return out


def normalised_blend(voice: str, blend: list[dict[str, Any]],
                     known: list[str] | None = None) -> list[tuple[str, float]] | None:
    """The style mix to synthesize, or None when it is just ``voice`` itself.

    Zero weights drop out; names the engine does not know drop out (a saved
    file can outlive a voices file). Weights are normalised to sum to 1.
    """
    parts = [(e["voice"], e["weight"]) for e in blend
             if e["weight"] > 0 and (known is None or e["voice"] in known)]
    total = sum(w for _, w in parts)
    if not parts or total <= 0:
        return None
    if len(parts) == 1 and parts[0][0] == voice:
        return None
    return [(n, w / total) for n, w in parts]


def merge(saved: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    """Defaults, then the saved entry, then the per-request override."""
    eff = defaults()
    eff.update(saved)
    if override:
        eff.update(override)
    return eff


def needs_post(settings: dict[str, Any]) -> bool:
    return any(float(settings.get(k, 0.0)) != 0.0 for k in POST_KEYS)


# --------------------------------------------------------------------------
# Settings file
# --------------------------------------------------------------------------


class TuningStore:
    """The per-voice settings file. Every read checks the mtime first."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._stamp: tuple[int, int] | None = None
        self._raw: dict[str, Any] = {}       # voice -> entry as stored (valid or not)
        self._voices: dict[str, dict[str, Any]] = {}  # voice -> validated entry
        self.error: str | None = None
        self._logged: set[tuple[Any, ...]] = set()
        # Designed voices whose saved settings could not be spoken (the
        # original sound was used instead): voice -> the settings that failed.
        self._failed: dict[str, dict[str, Any]] = {}

    def _log_once(self, key: tuple[Any, ...], msg: str, *args: Any) -> None:
        if key not in self._logged:
            self._logged.add(key)
            log.warning(msg, *args)

    def reload(self) -> None:
        """Re-read the file if it changed. Never raises."""
        try:
            st = self.path.stat()
        except FileNotFoundError:
            if self._stamp is not None or self._voices or self.error:
                log.info("tuning file %s is gone; using default voice settings", self.path)
            self._stamp, self._raw, self._voices, self.error = None, {}, {}, None
            return
        except OSError as exc:
            self._log_once(("stat", str(exc)), "tuning file unreadable (%s); using defaults", exc)
            self._raw, self._voices, self.error = {}, {}, f"unreadable: {exc}"
            return
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp == self._stamp:
            return
        self._stamp = stamp
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("voices", {}), dict):
                raise ValueError("expected {\"version\": 1, \"voices\": {...}}")
        except (OSError, ValueError) as exc:
            self._log_once(("file", stamp), "tuning file %s ignored: %s", self.path, exc)
            self._raw, self._voices, self.error = {}, {}, f"ignored: {exc}"
            return
        raw = dict(data.get("voices", {}))
        voices: dict[str, dict[str, Any]] = {}
        bad: list[str] = []
        for voice, entry in raw.items():
            if not isinstance(voice, str):
                continue
            if voice.startswith(DESIGNED_PREFIX):
                continue  # validated where the voice's kind is known: raw()
            try:
                voices[voice] = validate_entry(entry)
            except TuningError as exc:
                bad.append(voice)
                self._log_once(("entry", voice, stamp), "tuning entry %r ignored: %s", voice, exc)
        self._raw, self._voices = raw, voices
        self.error = f"ignored entries: {', '.join(sorted(bad))}" if bad else None

    def get(self, voice: str) -> dict[str, Any]:
        self.reload()
        return dict(self._voices.get(voice, {}))

    def raw(self, voice: str) -> Any:
        """A designed voice's entry as stored (None when there is none). The
        caller validates it with designed_settings, which needs the voice's
        kind and its model's defaults."""
        self.reload()
        entry = self._raw.get(voice)
        return dict(entry) if isinstance(entry, dict) else entry

    def log_bad_designed(self, voice: str, reason: str) -> None:
        self._log_once(("designed", voice, self._stamp), "tuning entry %r ignored: %s", voice, reason)

    # How live speech got on with a designed voice's saved settings.

    def note_failure(self, voice: str, used: dict[str, Any], reason: str) -> None:
        first = voice not in self._failed
        self._failed[voice] = dict(used)
        if first:
            log.warning("saved settings for %s could not be spoken (%s); used the original sound",
                        voice, reason)

    def note_success(self, voice: str, used: dict[str, Any]) -> None:
        if self._failed.get(voice) == used:
            del self._failed[voice]

    def failed(self, voice: str) -> bool:
        return voice in self._failed

    def all(self) -> dict[str, dict[str, Any]]:
        self.reload()
        return {k: dict(v) for k, v in self._voices.items()}

    def put(self, voice: str, entry: dict[str, Any]) -> None:
        """Replace one voice's entry and write the file atomically."""
        self.reload()
        raw = dict(self._raw)
        raw[voice] = entry
        payload = json.dumps({"version": FILE_VERSION, "voices": raw}, indent=2, sort_keys=True) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tuning-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._stamp = None  # force the next read to pick up what was written
        self._failed.pop(voice, None)
        self.reload()


# --------------------------------------------------------------------------
# Pitch: speed compensation and a streaming windowed-sinc resampler
# --------------------------------------------------------------------------


def pitch_ratio(cents: float) -> float:
    return 2.0 ** (float(cents) / 1200.0)


def plan_speed(speed: float, cents: float) -> tuple[float, float]:
    """(engine speed, resample step) for a requested speed and pitch.

    Raising pitch by r means reading the audio r times faster (step r), which
    shortens it by r; so the engine is asked to speak r times slower first.
    The engine speed is clamped to 0.5..2.0, in which case length drifts.
    """
    r = pitch_ratio(cents)
    engine = min(ENGINE_MAX_SPEED, max(ENGINE_MIN_SPEED, float(speed) / r))
    return engine, r


_HALF = 16      # taps each side of the interpolation point
_BETA = 8.0     # Kaiser window shape
_PHASES = 512   # fractional positions in the kernel table


class SincResampler:
    """Arbitrary-ratio resampler: output sample k sits at input position k*step.

    step > 1 shortens the audio and raises pitch (with an anti-alias cutoff
    of 1/step); step < 1 lengthens it and lowers pitch. State carries across
    ``process`` calls; ``finish`` flushes the tail.
    """

    def __init__(self, step: float, half: int = _HALF):
        if step <= 0:
            raise ValueError("step must be positive")
        self.step = float(step)
        self.half = half
        self.cutoff = min(1.0, 1.0 / self.step) * (0.97 if self.step != 1.0 else 1.0)
        self._buf = np.zeros(half, dtype=np.float64)   # leading zeros
        self._base = -half          # absolute input index of _buf[0]
        self._pos = 0.0             # absolute input position of the next output
        self._n_in = 0
        self._n_out = 0
        self._offsets = np.arange(-half + 1, half + 1)  # 2*half taps
        self._table: np.ndarray | None = None

    def _exact_kernel(self, frac: np.ndarray) -> np.ndarray:
        x = self._offsets[None, :] - frac[:, None]          # distance from each tap
        fc = self.cutoff
        h = fc * np.sinc(fc * x)
        w = np.i0(_BETA * np.sqrt(np.clip(1.0 - (x / self.half) ** 2, 0.0, 1.0))) / np.i0(_BETA)
        k = h * w
        return k / k.sum(axis=1, keepdims=True)              # unity gain at DC

    def _kernel(self, frac: np.ndarray) -> np.ndarray:
        # np.i0 per output sample is slow (RTF ~0.13 measured); a table of
        # _PHASES fractional offsets, interpolated linearly, is not.
        if self._table is None:
            self._table = self._exact_kernel(np.arange(_PHASES + 1) / _PHASES)
        fp = frac * _PHASES
        p0 = np.minimum(np.floor(fp).astype(np.int64), _PHASES - 1)
        a = (fp - p0)[:, None]
        return (1.0 - a) * self._table[p0] + a * self._table[p0 + 1]

    def _run(self, limit: int | None) -> np.ndarray:
        end = self._base + len(self._buf)                     # one past last input index
        last = end - 1 - self.half                            # largest usable floor(pos)
        if last < self._pos:
            return np.zeros(0)
        count = int(math.floor((last - self._pos) / self.step)) + 1
        if limit is not None:
            count = min(count, max(0, limit - self._n_out))
        if count <= 0:
            return np.zeros(0)
        pos = self._pos + self.step * np.arange(count)
        idx = np.floor(pos).astype(np.int64)
        frac = pos - idx
        gather = (idx - self._base)[:, None] + self._offsets[None, :]
        out = np.einsum("ij,ij->i", self._buf[gather], self._kernel(frac))
        self._pos = self._pos + self.step * count
        self._n_out += count
        keep_from = int(math.floor(self._pos)) - self.half + 1 - self._base
        if keep_from > 0:
            self._buf = self._buf[keep_from:]
            self._base += keep_from
        return out

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        self._n_in += len(x)
        self._buf = np.concatenate([self._buf, x])
        return self._run(None)

    def finish(self) -> np.ndarray:
        total = int(math.ceil(self._n_in / self.step))
        self._buf = np.concatenate([self._buf, np.zeros(self.half + 1)])
        return self._run(total)


# --------------------------------------------------------------------------
# EQ: RBJ biquads, folded into one FIR and applied by overlap-add
# --------------------------------------------------------------------------

FIR_TAPS = 4096


def rbj(kind: str, freq: float, q: float, gain_db: float, rate: int = SAMPLE_RATE) -> tuple[np.ndarray, np.ndarray]:
    """RBJ Audio EQ Cookbook biquad, normalised so a[0] == 1."""
    a_lin = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / rate
    cos_w0, sin_w0 = math.cos(w0), math.sin(w0)
    alpha = sin_w0 / (2.0 * q)
    if kind == "peaking":
        b = [1 + alpha * a_lin, -2 * cos_w0, 1 - alpha * a_lin]
        a = [1 + alpha / a_lin, -2 * cos_w0, 1 - alpha / a_lin]
    elif kind == "lowshelf":
        sq = 2.0 * math.sqrt(a_lin) * alpha
        b = [a_lin * ((a_lin + 1) - (a_lin - 1) * cos_w0 + sq),
             2 * a_lin * ((a_lin - 1) - (a_lin + 1) * cos_w0),
             a_lin * ((a_lin + 1) - (a_lin - 1) * cos_w0 - sq)]
        a = [(a_lin + 1) + (a_lin - 1) * cos_w0 + sq,
             -2 * ((a_lin - 1) + (a_lin + 1) * cos_w0),
             (a_lin + 1) + (a_lin - 1) * cos_w0 - sq]
    else:
        raise ValueError(f"unknown band kind {kind!r}")
    b_arr, a_arr = np.array(b, dtype=np.float64), np.array(a, dtype=np.float64)
    return b_arr / a_arr[0], a_arr / a_arr[0]


def _biquad(b: np.ndarray, a: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Direct form I, one sample at a time. Only ever run on a short impulse."""
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    b0, b1, b2 = float(b[0]), float(b[1]), float(b[2])
    a1, a2 = float(a[1]), float(a[2])
    for n, xn in enumerate(x.tolist()):
        yn = b0 * xn + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        y[n] = yn
        x2, x1, y2, y1 = x1, xn, y1, yn
    return y


@lru_cache(maxsize=32)
def eq_impulse(gains: tuple[float, float, float, float], taps: int = FIR_TAPS) -> np.ndarray:
    """Impulse response of the four bands in series, for the given gains."""
    h = np.zeros(taps)
    h[0] = 1.0
    for key, gain in zip(("body_db", "mud_db", "presence_db", "air_db"), gains):
        if gain == 0.0:
            continue
        kind, freq, q = BANDS[key]
        b, a = rbj(kind, freq, q, gain)
        h = _biquad(b, a, h)
    h.setflags(write=False)
    return h


class OverlapAddFIR:
    """Streaming FIR: output has the input's length; the ring-out of one
    chunk is added into the start of the next (the carried filter state)."""

    def __init__(self, h: np.ndarray):
        self.h = np.asarray(h, dtype=np.float64)
        self._tail = np.zeros(len(self.h) - 1)

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        if n == 0:
            return np.zeros(0)
        size = n + len(self.h) - 1
        nfft = 1 << (size - 1).bit_length()
        y = np.fft.irfft(np.fft.rfft(x, nfft) * np.fft.rfft(self.h, nfft), nfft)[:size]
        # The old tail (len(h)-1 samples) always fits inside this chunk's
        # full convolution (n + len(h) - 1 samples), however short the chunk.
        y[: len(self._tail)] += self._tail
        self._tail = y[n:].copy()
        return y[:n].copy()


# --------------------------------------------------------------------------
# Gain and soft limiter
# --------------------------------------------------------------------------

KNEE = 0.89  # about -1 dBFS: everything quieter passes untouched


def soft_limit(x: np.ndarray, knee: float = KNEE) -> np.ndarray:
    """Linear below the knee, then a tanh curve that never reaches 1.0."""
    y = np.array(x, dtype=np.float64, copy=True)
    over = np.abs(y) > knee
    if over.any():
        mag = np.abs(y[over])
        span = 1.0 - knee
        y[over] = np.sign(y[over]) * (knee + span * np.tanh((mag - knee) / span))
    return y


def to_int16(x: np.ndarray) -> bytes:
    return np.clip(np.rint(x * 32767.0), -32767, 32767).astype("<i2").tobytes()


class PostChain:
    """int16 chunks in, int16 chunks out: pitch, EQ, gain, soft limit."""

    def __init__(self, settings: dict[str, Any]):
        cents = float(settings.get("pitch_cents", 0.0))
        self.resampler = SincResampler(pitch_ratio(cents)) if cents != 0.0 else None
        gains = tuple(float(settings.get(k, 0.0)) for k in ("body_db", "mud_db", "presence_db", "air_db"))
        self.eq = OverlapAddFIR(eq_impulse(gains)) if any(g != 0.0 for g in gains) else None
        self.gain = 10.0 ** (float(settings.get("gain_db", 0.0)) / 20.0)
        self._carry = b""

    def _shape(self, x: np.ndarray) -> bytes:
        if self.eq is not None:
            x = self.eq.process(x)
        if len(x) == 0:
            return b""
        return to_int16(soft_limit(x * self.gain))

    def process(self, chunk: bytes) -> bytes:
        data = self._carry + chunk
        whole = len(data) - (len(data) % 2)
        self._carry = data[whole:]
        x = np.frombuffer(data[:whole], dtype="<i2").astype(np.float64) / 32767.0
        if self.resampler is not None:
            x = self.resampler.process(x)
        return self._shape(x)

    def finish(self) -> bytes:
        if self.resampler is None:
            return b""
        return self._shape(self.resampler.finish())


# --------------------------------------------------------------------------
# Designed voices (Jarvis)
# --------------------------------------------------------------------------
#
# Ported from PR #571's control table (WS-44, 2026-12-22), recast in this
# module's knob shape. The four bands reuse the Kokoro keys because they are
# the same four places in the spectrum (see BANDS above); for a designed voice
# they are the Full Isolation chain's own peaking filters, so their defaults
# are that chain's gains rather than 0.

ISOLATION = "isolation"   # a designed voice with output_effect full-isolation-v1
DESIGNED = "designed"     # a designed voice with no output effect

_ISO = (ISOLATION,)
_ALL = (ISOLATION, DESIGNED)

# key -> (label, min, max, step, default, unit, group, kinds, stage, integer).
# default None: "whatever the loaded model uses" (read from the model; the
# knob is offered only once that is known). stage: model | helper | effect |
# output. group: where the tab draws it.
DESIGNED_KNOBS: dict[str, tuple] = {
    "speed": ("Pace", 0.8, 1.25, 0.05, 1.0, "x", "delivery", _ISO, "helper", False),
    "pitch_cents": ("Pitch", -400.0, 600.0, 10.0, 100.0, "cents", "delivery", _ISO, "helper", True),
    "expressiveness": ("Expressiveness", 0.5, 1.1, 0.05, None, "", "delivery", _ALL, "model", False),
    "body_db": ("Body", -6.0, 6.0, 0.1, 1.9, "dB", "tone", _ISO, "effect", False),
    "mud_db": ("Mud", -6.0, 6.0, 0.1, -1.5, "dB", "tone", _ISO, "effect", False),
    "presence_db": ("Presence", -6.0, 6.0, 0.1, 1.8, "dB", "tone", _ISO, "effect", False),
    "air_db": ("Air", -6.0, 6.0, 0.05, 0.65, "dB", "tone", _ISO, "effect", False),
    "gain_db": ("Volume", -12.0, 6.0, 0.5, 0.0, "dB", "tone", _ALL, "output", False),
    "overlap": ("Pitch smoothing", 3.0, 32.0, 1.0, 16.0, "", "advanced", _ISO, "helper", True),
    "body_hz": ("Body centre", 120.0, 320.0, 5.0, 225.0, "Hz", "advanced", _ISO, "effect", False),
    "body_q": ("Body focus", 0.3, 3.0, 0.05, 0.85, "", "advanced", _ISO, "effect", False),
    "mud_hz": ("Mud centre", 280.0, 600.0, 5.0, 360.0, "Hz", "advanced", _ISO, "effect", False),
    "mud_q": ("Mud focus", 0.3, 3.0, 0.05, 0.85, "", "advanced", _ISO, "effect", False),
    "presence_hz": ("Presence centre", 1800.0, 4500.0, 50.0, 2850.0, "Hz", "advanced", _ISO, "effect", False),
    "presence_q": ("Presence focus", 0.3, 3.0, 0.05, 0.9, "", "advanced", _ISO, "effect", False),
    "air_hz": ("Air centre", 4500.0, 9000.0, 100.0, 5300.0, "Hz", "advanced", _ISO, "effect", False),
    "air_q": ("Air focus", 0.3, 3.0, 0.05, 1.1, "", "advanced", _ISO, "effect", False),
    "top_p": ("Sound range", 0.7, 1.0, 0.05, None, "", "advanced", _ALL, "model", False),
    "top_k": ("Choices per step", 10.0, 100.0, 5.0, None, "", "advanced", _ALL, "model", True),
    # mlx-audio 0.6.9 raises anything below 1.5 to 1.5 when cloning from a
    # reference (qwen3_tts.py, ICL mode), so lower values would do nothing.
    "repetition_penalty": ("Repeat avoidance", 1.5, 2.0, 0.05, None, "", "advanced", _ALL, "model", False),
}

# Our name for a model setting -> the generate() argument it becomes
# (mlx-audio 0.6.9 Qwen3TTS.generate takes all four by these names).
GENERATE_ARGS = {"expressiveness": "temperature", "top_p": "top_p", "top_k": "top_k",
                 "repetition_penalty": "repetition_penalty"}
HELPER_KEYS = tuple(k for k, v in DESIGNED_KNOBS.items() if v[8] == "helper")
MODEL_KEYS = tuple(GENERATE_ARGS)
BAND_NAMES = ("body", "mud", "presence", "air")
# Any of these can push a peak past full scale, so they switch the limiter on.
LEVEL_KEYS = frozenset(["gain_db"] + [f"{b}_{p}" for b in BAND_NAMES for p in ("db", "hz", "q")])
# Raw-file keys a designed entry may carry besides its knobs: the app always
# sends "blend": [] (it is a Kokoro knob), so an empty one is accepted.
_DESIGNED_IGNORED = ("blend",)

DESIGNED_NOTES = {
    "speed": "Pace without changing pitch, done by the pitch helper (needs the rebuilt helper).",
    "pitch_cents": ("100 cents is one semitone; Jarvis is normally raised by 100. "
                    "Formants are kept (time-pitch, not tape)."),
    "expressiveness": ("The model's sampling temperature: lower is steadier, higher is livelier "
                       "but can stumble. Previews use a fixed seed so you hear the same take."),
    "body_db": "Peak filter before the denoiser (centre below): chest and warmth.",
    "mud_db": "Peak filter after the pitch helper: cut it to clear a boxy sound.",
    "presence_db": "Peak filter after the pitch helper: articulation and forwardness.",
    "air_db": "Peak filter after the pitch helper: breath and crispness on S and T.",
    "gain_db": "Output level. A soft limiter keeps boosts from clipping.",
    "overlap": "How finely the pitch and pace change is blended; higher is smoother.",
    "top_p": "Lower keeps to the model's most likely sounds; 1 allows all of them.",
    "top_k": "How many candidate sounds the model picks from at each step.",
    "repetition_penalty": "How hard the model avoids repeating a sound; too high can distort words.",
}


def designed_kind(output_effect: str | None) -> str:
    return ISOLATION if output_effect else DESIGNED


def designed_knobs(kind: str, *, helper_can_tune: bool | None = True,
                   model_defaults: dict[str, Any] | None = None) -> list[str]:
    """The knobs one designed voice offers now, in table order.

    Helper knobs need a rebuilt pitch helper; model knobs need the model's own
    defaults (so an untouched slider can be recognised and left out).
    """
    out = []
    for key, spec in DESIGNED_KNOBS.items():
        if kind not in spec[7]:
            continue
        if spec[8] == "helper" and helper_can_tune is not True:
            continue
        if spec[8] == "model" and (model_defaults is None or key not in model_defaults):
            continue
        out.append(key)
    return out


def designed_default(key: str, model_defaults: dict[str, Any] | None) -> float | None:
    default = DESIGNED_KNOBS[key][4]
    if default is None and model_defaults is not None:
        default = model_defaults.get(key)
    return None if default is None else float(default)


def designed_ranges(keys: list[str], model_defaults: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out = {}
    for key in keys:
        label, lo, hi, step, _d, unit, group, _k, _s, _i = DESIGNED_KNOBS[key]
        default = designed_default(key, model_defaults)
        if default is None:
            continue
        # A checkpoint whose own default sits outside the slider still shows it.
        out[key] = {"label": label, "min": min(lo, default), "max": max(hi, default),
                    "step": step, "default": default, "unit": unit, "group": group}
    return out


def designed_settings(kind: str, entry: Any,
                      model_defaults: dict[str, Any] | None = None) -> dict[str, float | int]:
    """Only the values that differ from today's sound; TuningError says why not.

    A model knob is kept when the model's defaults are not known yet; it is
    compared again when the voice speaks (``drop_model_defaults``).
    """
    if not isinstance(entry, dict):
        raise TuningError("settings must be a JSON object")
    out: dict[str, float | int] = {}
    for key, value in entry.items():
        if key in _DESIGNED_IGNORED:
            if value not in ([], None):
                raise TuningError("only Kokoro voices can be blended")
            continue
        spec = DESIGNED_KNOBS.get(key)
        if spec is None or kind not in spec[7]:
            raise TuningError(f"unknown setting {str(key)[:40]!r} for this voice")
        label, lo, hi, step, _d, _u, _g, _k, _stage, integer = spec
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise TuningError(f"{key} must be a number")
        default = designed_default(key, model_defaults)
        lo2 = lo if default is None else min(lo, default)
        hi2 = hi if default is None else max(hi, default)
        if not lo2 <= float(value) <= hi2:
            raise TuningError(f"{key} must be between {lo:g} and {hi:g}")
        if default is not None and abs(float(value) - default) < 1e-9:
            continue  # untouched slider, even when the default is off the grid
        # Snap to the slider's grid, so 0.8500000000000001 is 0.85.
        snapped = min(round(lo + round((float(value) - lo) / step) * step, 6), hi)
        snapped = max(snapped, lo)
        if default is not None and abs(snapped - default) < 1e-9:
            continue
        out[key] = int(round(snapped)) if integer else float(snapped)
    return out


def drop_model_defaults(settings: dict[str, Any], model_defaults: dict[str, Any] | None) -> dict[str, Any]:
    """Model knobs equal to what the model uses anyway do not change the call."""
    if not model_defaults:
        return dict(settings)
    return {k: v for k, v in settings.items()
            if not (k in MODEL_KEYS and k in model_defaults
                    and abs(float(v) - float(model_defaults[k])) < 1e-9)}


def generate_args(settings: dict[str, Any]) -> dict[str, Any]:
    """Extra generate() keyword arguments; empty unless a model knob is set."""
    return {arg: settings[key] for key, arg in GENERATE_ARGS.items() if key in settings}


def model_defaults(model: Any) -> dict[str, float | int] | None:
    """What the loaded Qwen3-TTS model uses when we pass nothing, by knob name.

    mlx-audio 0.6.9 resolves unset options in Qwen3TTS._resolve_generation_options
    (checkpoint generation_config, then 0.9 / 50 / 1.0 / 1.05). That is an
    internal method, so any surprise means "unknown" and the model knobs stay
    hidden, never an error.
    """
    try:
        resolve = getattr(model, "_resolve_generation_options", None)
        if resolve is None:
            return None
        options = resolve(temperature=None, max_tokens=None, top_k=None,
                          top_p=None, repetition_penalty=None)
        found: dict[str, float | int] = {}
        for key, arg in GENERATE_ARGS.items():
            value = options[arg]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                return None
            found[key] = value
        # Cloning from a reference never runs below 1.5 (see the table).
        found["repetition_penalty"] = max(float(found["repetition_penalty"]), 1.5)
        return found
    except Exception:  # noqa: BLE001 - optional information only
        return None


def _effect(settings: dict[str, Any], key: str) -> float:
    return float(settings.get(key, DESIGNED_KNOBS[key][4]))


def helper_args(settings: dict[str, Any]) -> tuple[tuple[str, ...], int]:
    """(arguments, rate in thousandths) for the pitch helper.

    No arguments at all when no helper knob differs, so today's sound runs
    today's exact command, whichever build of the helper is installed.
    """
    if not any(k in settings for k in HELPER_KEYS):
        return (), 1000
    rate = int(round(_effect(settings, "speed") * 1000))
    return ("--cents", str(int(round(_effect(settings, "pitch_cents")))),
            "--rate-milli", str(rate),
            "--overlap", str(int(round(_effect(settings, "overlap"))))), rate


def designed_pcm(audio: np.ndarray, settings: dict[str, Any]) -> bytes:
    """Float audio to int16 PCM: today's conversion unless a level knob is set,
    then the volume and the soft limiter (the same one Kokoro's chain uses)."""
    if LEVEL_KEYS.isdisjoint(settings):
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    gain = 10.0 ** (float(settings.get("gain_db", 0.0)) / 20.0)
    return to_int16(soft_limit(np.asarray(audio, dtype=np.float64) * gain))


def isolation_params(settings: dict[str, Any]) -> dict[str, Any] | None:
    """What full_isolation.IsolationStream takes, or None for today's sound."""
    if not any(DESIGNED_KNOBS[k][8] in ("helper", "effect", "output") for k in settings):
        return None
    args, rate = helper_args(settings)
    bands = tuple((_effect(settings, f"{b}_hz"), _effect(settings, f"{b}_q"), _effect(settings, f"{b}_db"))
                  for b in BAND_NAMES)
    post = None if LEVEL_KEYS.isdisjoint(settings) else (lambda audio: designed_pcm(audio, settings))
    return {"bands": bands, "helper_args": args, "rate_milli": rate, "post": post}
