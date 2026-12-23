"""What can be tuned about Mortimer's voice, and where the choices are kept.

The table below is the one list of adjustable settings: the API offers it, the
validation enforces it and the effects read their defaults from it. A setting
that equals its default is never stored or passed on, so "nothing saved" is the
same code path, and the same sound, as before tuning existed.

Standard library only at import (numpy loads inside `to_pcm`), so the bot's
test environment and the service's own can both use it.
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, NamedTuple

log = logging.getLogger("mortimer_speech")

KOKORO = "kokoro"          # ready-made Kokoro voices
DESIGNED = "designed"      # designed voices without an output effect
ISOLATION = "isolation"    # designed voices with full-isolation-v1

FILE_VERSION = 1
# The limiter only bends samples louder than this; full scale is 1.0.
LIMIT_KNEE = 0.8


class Control(NamedTuple):
    id: str
    label: str
    group: str               # voice | tone | delivery | advanced
    help: str
    unit: str
    min: float
    max: float
    step: float
    default: float | None    # None: "whatever the model itself uses"
    stage: str               # model | effect | output
    kinds: tuple[str, ...]
    integer: bool = False

    def as_json(self) -> dict[str, Any]:
        out = self._asdict()
        del out["kinds"]
        out["advanced"] = self.group == "advanced"
        # Kokoro has a pace too, but does it without the pitch helper.
        out["needs_helper"] = self.id in HELPER_IDS and self.stage == "effect"
        return out


_CLONED = (DESIGNED, ISOLATION)
_FX = (ISOLATION,)

CONTROLS: tuple[Control, ...] = (
    Control("pitch_cents", "Pitch", "voice",
            "How high or low the voice sits; 100 is one piano key up.",
            "cents", -400, 600, 10, 100, "effect", _FX, True),
    Control("volume_db", "Volume", "voice",
            "How loud this voice is; very loud peaks are rounded off, not cut.",
            "dB", -12, 6, 0.5, 0, "output", (KOKORO, DESIGNED, ISOLATION)),
    Control("warmth_db", "Warmth", "tone",
            "Low chest tone: more sounds fuller, less sounds thinner.",
            "dB", -6, 6, 0.1, 1.9, "effect", _FX),
    Control("body_db", "Body", "tone",
            "Lower middle tone: more sounds thicker or boxy, less sounds cleaner.",
            "dB", -6, 6, 0.1, -1.5, "effect", _FX),
    Control("clarity_db", "Clarity", "tone",
            "Brings the words forward; too much sounds harsh.",
            "dB", -6, 6, 0.1, 1.8, "effect", _FX),
    Control("crispness_db", "Crispness", "tone",
            "Sharpens sounds like S and T; too much hisses.",
            "dB", -6, 6, 0.05, 0.65, "effect", _FX),
    Control("pace", "Pace", "delivery",
            "How fast he talks, without changing how high the voice is.",
            "x", 0.8, 1.25, 0.05, 1.0, "effect", _FX),
    Control("pace", "Pace", "delivery",
            "How fast he talks.",
            "x", 0.8, 1.25, 0.05, 1.0, "model", (KOKORO,)),
    Control("expressiveness", "Expressiveness", "delivery",
            "How much the delivery varies: lower is steadier, higher is livelier but can stumble.",
            "", 0.5, 1.1, 0.05, None, "model", _CLONED),
    Control("overlap", "Pitch smoothing", "advanced",
            "How finely the pitch and pace change is blended; higher is smoother.",
            "", 3, 32, 1, 16, "effect", _FX, True),
    Control("warmth_hz", "Warmth center", "advanced",
            "Which low tone the Warmth slider works on.",
            "Hz", 120, 320, 5, 225, "effect", _FX),
    Control("warmth_q", "Warmth focus", "advanced",
            "How narrow the Warmth slider's reach is; lower spreads it wider.",
            "", 0.3, 3.0, 0.05, 0.85, "effect", _FX),
    Control("body_hz", "Body center", "advanced",
            "Which lower middle tone the Body slider works on.",
            "Hz", 280, 600, 5, 360, "effect", _FX),
    Control("body_q", "Body focus", "advanced",
            "How narrow the Body slider's reach is; lower spreads it wider.",
            "", 0.3, 3.0, 0.05, 0.85, "effect", _FX),
    Control("clarity_hz", "Clarity center", "advanced",
            "Which upper tone the Clarity slider works on.",
            "Hz", 1800, 4500, 50, 2850, "effect", _FX),
    Control("clarity_q", "Clarity focus", "advanced",
            "How narrow the Clarity slider's reach is; lower spreads it wider.",
            "", 0.3, 3.0, 0.05, 0.9, "effect", _FX),
    Control("crispness_hz", "Crispness center", "advanced",
            "Which high tone the Crispness slider works on.",
            "Hz", 4500, 9000, 100, 5300, "effect", _FX),
    Control("crispness_q", "Crispness focus", "advanced",
            "How narrow the Crispness slider's reach is; lower spreads it wider.",
            "", 0.3, 3.0, 0.05, 1.1, "effect", _FX),
    Control("top_p", "Word-sound range", "advanced",
            "Lower keeps to the model's most likely sounds; 1 allows all of them.",
            "", 0.7, 1.0, 0.05, None, "model", _CLONED),
    Control("top_k", "Choices per step", "advanced",
            "How many candidate sounds the model picks from at each moment.",
            "", 10, 100, 5, None, "model", _CLONED, True),
    # mlx-audio 0.6.9 raises anything below 1.5 to 1.5 when cloning, so lower
    # values would be a slider that does nothing.
    Control("repetition_penalty", "Repeat avoidance", "advanced",
            "How hard the model avoids repeating a sound; too high can distort words.",
            "", 1.5, 2.0, 0.05, None, "model", _CLONED),
)

# Our name for a model setting -> the generate() argument it becomes.
GENERATE_ARGS = {"expressiveness": "temperature", "top_p": "top_p", "top_k": "top_k",
                 "repetition_penalty": "repetition_penalty"}
# Settings only the rebuilt pitch helper can apply.
HELPER_IDS = ("pitch_cents", "pace", "overlap")
EQ_BANDS = ("warmth", "body", "clarity", "crispness")
# Any of these can push a peak past full scale, so they switch the limiter on.
LEVEL_IDS = frozenset(["volume_db"] + [f"{b}_{p}" for b in EQ_BANDS for p in ("db", "hz", "q")])

_EFFECT_DEFAULTS = {c.id: c.default for c in CONTROLS if ISOLATION in c.kinds}


def controls_for(kind: str) -> list[Control]:
    return [c for c in CONTROLS if kind in c.kinds]


def effect_value(settings: dict[str, Any], control_id: str) -> Any:
    """The chosen value, or the value the effects always used."""
    return settings.get(control_id, _EFFECT_DEFAULTS[control_id])


def _show(value: float) -> str:
    return f"{value:g}"


def _normalise(control: Control, value: Any) -> float | int | None:
    if value is None and control.default is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{control.id} must be a number")
    # Compare before any float(): a huge JSON integer would overflow it.
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{control.id} must be a finite number")
    if not control.min <= value <= control.max:
        raise ValueError(f"{control.id} must be between {_show(control.min)} "
                         f"and {_show(control.max)}")
    # Snap to the slider's grid, so 0.8500000000000001 from a browser is 0.85.
    # Python's round() keeps these on the same decimals the defaults use.
    steps = round((value - control.min) / control.step)
    snapped = min(round(control.min + steps * control.step, 6), control.max)
    return int(round(snapped)) if control.integer else float(snapped)


def validate(kind: str, settings: Any) -> dict[str, float | int]:
    """Only the values that differ from today's sound; ValueError says why not."""
    if not isinstance(settings, dict):
        raise ValueError("settings must be a JSON object")
    known = {c.id: c for c in controls_for(kind)}
    out: dict[str, float | int] = {}
    for key, value in settings.items():
        control = known.get(key)
        if control is None:
            raise ValueError(f"unknown setting {str(key)[:40]!r} for this voice")
        chosen = _normalise(control, value)
        if chosen is not None and chosen != control.default:
            out[key] = chosen
    return out


def model_stage(kind: str, settings: dict[str, Any]) -> dict[str, Any]:
    """The settings that need the voice model to speak again."""
    wanted = {c.id for c in controls_for(kind) if c.stage == "model"}
    return {k: v for k, v in settings.items() if k in wanted}


def generate_args(settings: dict[str, Any]) -> dict[str, Any]:
    """Extra generate() arguments; empty unless a model setting was chosen."""
    return {arg: settings[key] for key, arg in GENERATE_ARGS.items() if key in settings}


def model_defaults(model: Any) -> dict[str, float | int] | None:
    """What the loaded model uses when we pass nothing, by our setting names.

    Reads mlx-audio internals, so any surprise means "unknown", never an error.
    """
    try:
        resolve = getattr(model, "_resolve_generation_options", None)
        if resolve is not None:
            options = resolve(temperature=None, max_tokens=None, top_k=None,
                              top_p=None, repetition_penalty=None)
        else:
            options = model.generate_config
        found = {}
        for key, arg in GENERATE_ARGS.items():
            value = options[arg]
            if isinstance(value, bool) or not math.isfinite(value):
                return None
            found[key] = value
        # Cloning never runs below 1.5 (see the control table).
        found["repetition_penalty"] = max(found["repetition_penalty"], 1.5)
        return found
    except Exception:  # noqa: BLE001 - optional information only
        return None


def soft_limit(audio):
    """Round peaks off under full scale; identity below LIMIT_KNEE."""
    import numpy as np

    size = np.abs(audio)
    room = 1.0 - LIMIT_KNEE
    eased = LIMIT_KNEE + room * np.tanh((size - LIMIT_KNEE) / room)
    return np.where(size <= LIMIT_KNEE, audio, np.copysign(eased, audio))


def to_pcm(audio, settings: dict[str, Any]) -> bytes:
    """Float audio to 16-bit PCM, with the volume and limiter only when needed."""
    import numpy as np

    if not LEVEL_IDS.isdisjoint(settings):
        audio = soft_limit(audio * 10 ** (settings.get("volume_db", 0.0) / 20))
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


class TuningStore:
    """Saved settings per voice, in one small JSON file.

    Reading never raises: a bad file or a bad entry means today's sound plus a
    warning, because a typo must not cost Mortimer his voice. The file is only
    written by an explicit save or reset.

    Live speech reads this on the event loop, so readers never wait for the
    disk: `_writing` keeps writers in line, `_lock` only guards memory.
    """

    def __init__(self, path: Path):
        self._path = Path(path)
        self._writing = threading.Lock()
        self._lock = threading.Lock()
        self._voices: dict[str, Any] = {}
        self._file_warning: str | None = None
        self._voice_warnings: dict[str, str] = {}
        self._failed: set[str] = set()         # last try with saved settings failed
        self._failure_logged: set[str] = set()
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != FILE_VERSION:
                raise ValueError("not a version 1 settings file")
            if not isinstance(data.get("voices"), dict):
                raise ValueError("no voices in it")
            self._voices = data["voices"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, RecursionError) as exc:
            self._file_warning = ("The saved voice settings could not be read, so every "
                                  "voice uses its original sound.")
            log.warning("tuning file ignored (%s)", type(exc).__name__)

    def warning(self) -> str | None:
        with self._lock:
            parts = [self._file_warning] if self._file_warning else []
            return " ".join(parts + list(self._voice_warnings.values())) or None

    def get(self, voice: str, kind: str) -> dict[str, float | int]:
        with self._lock:
            saved = self._voices.get(voice)
            if saved is None:
                return {}
            try:
                return validate(kind, saved)
            except Exception as exc:  # noqa: BLE001 - never lose the voice
                if voice not in self._voice_warnings:
                    self._voice_warnings[voice] = (
                        f"The saved settings for {voice} are not valid, so it uses its "
                        "original sound.")
                    log.warning("saved settings for %s ignored: %s", voice, exc)
                return {}

    def save(self, voice: str, kind: str, settings: Any) -> dict[str, float | int]:
        chosen = validate(kind, settings)
        with self._writing:
            self._replace(voice, chosen)
        return dict(chosen)

    def reset(self, voice: str) -> None:
        with self._writing:
            if voice in self._voices or self._file_warning:
                self._replace(voice, {})

    # ---- how live speech got on with the saved settings

    def note_failure(self, voice: str, kind: str, used: dict[str, Any], reason: str) -> None:
        """These settings could not be spoken; the original sound was used."""
        if self.get(voice, kind) != used:
            return  # changed while he was speaking: says nothing about the new ones
        with self._lock:
            self._failed.add(voice)
            first = voice not in self._failure_logged
            self._failure_logged.add(voice)
        if first:
            log.warning("saved settings for %s could not be spoken (%s); "
                        "using the original sound", voice, reason)

    def note_success(self, voice: str, kind: str, used: dict[str, Any]) -> None:
        if voice in self._failed and self.get(voice, kind) == used:
            with self._lock:
                self._failed.discard(voice)

    def failed(self, voice: str) -> bool:
        with self._lock:
            return voice in self._failed

    # ---- writing; the caller holds `_writing`

    def _replace(self, voice: str, chosen: dict[str, Any]) -> None:
        # A nested entry is never a set of settings, and a deep one cannot even
        # be written back. Leaving it behind counts as losing something.
        dropped = {k for k, v in self._voices.items() if k != voice and not _flat(v)}
        voices = {k: v for k, v in self._voices.items() if k != voice and k not in dropped}
        if chosen:
            voices[voice] = chosen
        self._write({"version": FILE_VERSION, "voices": voices},
                    keep_old=bool(self._file_warning or dropped))
        # Only after the file is safely in place: memory and disk agree.
        with self._lock:
            self._voices = voices
            self._file_warning = None
            for name in dropped | {voice}:
                self._voice_warnings.pop(name, None)
            self._failed.discard(voice)
            self._failure_logged.discard(voice)

    def _write(self, data: dict[str, Any], keep_old: bool = False) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self._path.parent, prefix=".tuning-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            if keep_old:
                self._keep_old_file()
            os.replace(name, self._path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def _keep_old_file(self) -> None:
        """Give the file we could not use a second name before replacing it.

        A link, not a move: the original stays in place until the new file
        lands on it, and an earlier .bad file is never overwritten.
        """
        try:
            os.link(self._path, self._path.with_name(self._path.name + ".bad"))
        except (FileExistsError, FileNotFoundError):
            pass  # an earlier copy is kept, or someone removed the file


def _flat(entry: Any) -> bool:
    return isinstance(entry, dict) and not any(
        isinstance(value, (dict, list)) for value in entry.values())


class TakeCache:
    """The last few raw model recordings, so moving a tone slider replays the
    same take through the effects instead of asking the model again."""

    MAX_TAKES = 8
    MAX_SAMPLES = 60 * 24000  # per take

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._takes: OrderedDict[Any, list] = OrderedDict()

    @staticmethod
    def key(kind: str, voice: str, text: str, seed: int | None, settings: dict) -> tuple:
        return voice, text, seed, tuple(sorted(model_stage(kind, settings).items()))

    def get(self, key: tuple) -> list | None:
        with self._lock:
            if key in self._takes:
                self._takes.move_to_end(key)
            return self._takes.get(key)

    def put(self, key: tuple, chunks: list) -> None:
        """Only complete takes; an empty or very long one is not worth keeping."""
        if not 0 < sum(len(c) for c in chunks) <= self.MAX_SAMPLES:
            return
        with self._lock:
            self._takes[key] = chunks
            self._takes.move_to_end(key)
            while len(self._takes) > self.MAX_TAKES:
                self._takes.popitem(last=False)
