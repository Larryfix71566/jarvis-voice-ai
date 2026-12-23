"""Mortimer local speech service (WS-44, closure plan 10.5).

A tiny HTTP server that runs Kokoro (kokoro-onnx) in its own process and
environment so the bot can keep numpy==1.26.4. It listens on 127.0.0.1 only
(the host is deliberately not configurable) and speaks raw audio:

  GET  /health      -> {"ok": true, "engine": ..., "sample_rate": 24000}
  GET  /voices      -> {"voices": [...], "sample_rate": 24000}
  POST /warm        -> body {"voice"}; starts loading a designed voice
                       (see "Designed voices" below); never blocks.
  POST /synthesize  -> body {"text", "voice", "speed"?}; the response is raw
                       16-bit signed little-endian mono PCM at 24000 Hz,
                       streamed one chunk per phrase as Kokoro produces it.
                       Header X-Sample-Rate repeats the rate.
  GET    /tune          -> the tuning page (tune.html), for a browser on this Mac
  GET    /tune/state    -> what can be adjusted per voice, and what is saved
  POST   /tune/preview  -> body {"voice", "text", "settings"?, "seed"?}; speaks
                           with those settings without saving them
  PUT    /tune/settings -> body {"voice", "settings"}; saves, and the next
                           sentence uses them (no restart)
  DELETE /tune/settings -> body {"voice"}; back to the original sound

Nothing saved means exactly the original sound (see tuning.py). Requests that a
web page on another site could send are refused (see `guard`).

Designed voices (optional): a Qwen3-TTS Base model (mlx-audio, Apple silicon)
conditioned on a reference WAV that was generated locally by VoiceDesign. Each
lives in models/designed/<name>/voice.json and is offered as "designed:<name>".
Kokoro stays the default and the fallback; with none installed nothing changes.

Nothing here imports the bot. The engine is injected into `make_app`, so the
request handling is testable with a fake engine and no Kokoro installed.

    python mortimer_speech.py --download   # fetch model + voices files
    python mortimer_speech.py              # serve on 127.0.0.1:7863
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as WorkerTimeout
from contextlib import aclosing
from pathlib import Path
from typing import Any, AsyncIterator, Iterator, NamedTuple, Protocol

from aiohttp import web

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # tests load this file by path, not from here
    sys.path.append(str(HERE))

import tuning  # noqa: E402

log = logging.getLogger("mortimer_speech")

HOST = "127.0.0.1"  # fixed on purpose: this service is never reachable off-box
DEFAULT_PORT = 7863
SAMPLE_RATE = 24000  # Kokoro's native rate; no resampling happens here
MAX_TEXT_CHARS = 5000
MIN_SPEED, MAX_SPEED = 0.5, 2.0
MAX_PREVIEW_CHARS = 600
MAX_SEED = 2**32 - 1
DEFAULT_SEED = 1
# How long a live sentence waits for a preview to let go of the model. The model
# can only stop between chunks (0.32 s of audio each).
PREEMPT_WAIT_S = 2.0

DEFAULT_MODEL_DIR = HERE / "models"
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_URL = _RELEASE + MODEL_FILE
VOICES_URL = _RELEASE + VOICES_FILE
TUNING_FILE = DEFAULT_MODEL_DIR / "tuning.json"  # git-ignored, survives deploys


DESIGNED_PREFIX = "designed:"
DEFAULT_DESIGNED_DIR = HERE / "models" / "designed"
DESIGNED_MODEL_DEFAULT = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
VOICE_DESIGN_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16"
VOICE_FILE = "voice.json"
STREAMING_INTERVAL_S = 0.32
FULL_ISOLATION = "full-isolation-v1"

ENGINE_KEY: "web.AppKey[Any]" = web.AppKey("engine")


class Engine(Protocol):
    name: str

    def voices(self) -> list[str]: ...

    def stream(self, text: str, voice: str, speed: float) -> AsyncIterator[bytes]:
        """Yield int16 mono PCM chunks at SAMPLE_RATE."""
        ...


def lang_for_voice(voice: str) -> str:
    """Kokoro voice ids start with a language letter: a* American, b* British."""
    return "en-gb" if voice.startswith("b") else "en-us"


class VoiceNotReady(Exception):
    def __init__(self, state: str):
        super().__init__(f"voice not ready ({state})")
        self.state = state


class HelperTooOld(Exception):
    """The installed pitch helper cannot do what a preview asked for."""

    def __init__(self) -> None:
        super().__init__(HELPER_TOO_OLD)


HELPER_TOO_OLD = (
    "The pitch helper installed on this Mac is an older build, so pitch, pace and pitch "
    "smoothing stay at their original values. Run setup.sh --pitch-helper, then restart "
    "the speech service.")
SAVED_FAILED = (
    "Mortimer could not speak with the settings saved for this voice, so he used its "
    "original sound. Change them and save again, or reset to the original.")


def _open_stream(engine: Any, text: str, voice: str, speed: float | None) -> AsyncIterator[bytes]:
    """speed None means the caller named none. Engines that know about saved
    settings use the saved pace then; any other engine gets 1.0, as always."""
    if speed is None and not getattr(engine, "reads_saved_pace", False):
        speed = 1.0
    return engine.stream(text, voice, speed)


class KokoroEngine:
    name = "kokoro-onnx"
    reads_saved_pace = True

    def __init__(self, model_path: Path, voices_path: Path,
                 store: tuning.TuningStore | None = None):
        from kokoro_onnx import Kokoro  # with numpy 2, in this service's venv only

        self._kokoro = Kokoro(str(model_path), str(voices_path))
        self.store = store
        self._takes = tuning.TakeCache()
        self._live = 0
        self._halt: list[str] | None = None  # a reason in here ends the preview

    def voices(self) -> list[str]:
        return sorted(self._kokoro.get_voices())

    async def _samples(self, text: str, voice: str, speed: float) -> AsyncIterator[Any]:
        async with aclosing(self._kokoro.create_stream(
            text, voice=voice, speed=speed, lang=lang_for_voice(voice)
        )) as source:
            async for samples, rate in source:
                if rate != SAMPLE_RATE:  # never expected; fail loudly, not silently
                    raise RuntimeError(f"kokoro returned {rate} Hz, expected {SAMPLE_RATE}")
                yield samples

    async def stream(self, text: str, voice: str, speed: float | None) -> AsyncIterator[bytes]:
        settings = self.store.get(voice, tuning.KOKORO) if self.store else {}
        self.cancel_preview()
        self._live += 1
        spoke = False
        reason = "no audio"
        try:
            # Saved settings that break the voice must not silence it: until
            # something was heard, one more go with the original sound.
            for chosen in ([settings, {}] if settings else [{}]):
                pace = chosen.get("pace", 1.0) if speed is None else speed
                try:
                    async with aclosing(self._samples(text, voice, pace)) as source:
                        async for samples in source:
                            pcm = tuning.to_pcm(samples, chosen)
                            spoke = spoke or bool(pcm)
                            yield pcm
                except Exception as exc:  # noqa: BLE001 - re-raised unless there is a second go
                    if spoke or not chosen:
                        raise
                    reason = type(exc).__name__
                if spoke:
                    break
            if spoke and settings:
                if chosen:
                    self.store.note_success(voice, tuning.KOKORO, settings)
                else:
                    self.store.note_failure(voice, tuning.KOKORO, settings, reason)
        finally:
            self._live -= 1

    @property
    def speaking(self) -> bool:
        return self._live > 0

    def cancel_preview(self, reason: str = "speaking") -> None:
        if self._halt is not None:
            self._halt.append(reason)

    def preview(self, text: str, voice: str, settings: dict[str, Any],
                seed: int) -> tuple[bool, AsyncIterator[bytes]]:
        """(came from the cache, audio). Kokoro says a sentence the same way
        every time, so the seed plays no part here."""
        if self.speaking:
            raise VoiceNotReady("speaking")
        self.cancel_preview("replaced")
        key = tuning.TakeCache.key(tuning.KOKORO, voice, text, None, settings)
        take = self._takes.get(key)
        return take is not None, self._preview_audio(text, voice, settings, key, take)

    async def _preview_audio(self, text, voice, settings, key, take) -> AsyncIterator[bytes]:
        halt = self._halt = []

        async def replay():
            for samples in take:
                yield samples

        source = replay() if take else self._samples(text, voice, settings.get("pace", 1.0))
        heard: list = []
        try:
            async with aclosing(source):
                async for samples in source:
                    if halt:
                        raise VoiceNotReady(halt[0])
                    heard.append(samples)
                    yield tuning.to_pcm(samples, settings)
            if not take:
                self._takes.put(key, heard)
        finally:
            if self._halt is halt:
                self._halt = None

    def tunable(self) -> dict[str, dict[str, Any]]:
        return {v: {"kind": tuning.KOKORO, "state": "ready", "helper_can_tune": None,
                    "model_defaults": None} for v in self.voices()}


# --------------------------------------------------------------------------
# Designed voices
# --------------------------------------------------------------------------


class DesignedVoice(NamedTuple):
    # NamedTuple, not a dataclass: immutable all the same, and it survives being
    # loaded via spec_from_file_location without a sys.modules entry (as tests do).
    voice: str
    model: str
    ref_audio: Path
    ref_text: str
    lang_code: str
    description: str
    output_effect: str | None = None


def designed_dir() -> Path:
    return Path(os.environ.get("MORTIMER_SPEECH_DESIGNED_DIR", str(DEFAULT_DESIGNED_DIR)))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _load_voice_dir(sub: Path) -> DesignedVoice:
    """Parse and validate one voice directory; raises ValueError with the reason."""
    try:
        meta = json.loads((sub / VOICE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read {VOICE_FILE}: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{VOICE_FILE} is not a JSON object")
    voice = meta.get("voice")
    if not isinstance(voice, str) or not voice.startswith(DESIGNED_PREFIX):
        raise ValueError(f"voice must start with {DESIGNED_PREFIX!r}")
    if voice[len(DESIGNED_PREFIX):] != sub.name:
        raise ValueError(f"voice {voice!r} does not match directory name {sub.name!r}")
    ref_name = meta.get("ref_audio")
    if (not isinstance(ref_name, str) or not ref_name or "/" in ref_name
            or "\\" in ref_name or ".." in ref_name):
        raise ValueError("ref_audio must be a plain filename inside the voice directory")
    ref_path = sub / ref_name
    if not ref_path.is_file():
        raise ValueError(f"ref_audio {ref_name!r} does not exist")
    ref_text = meta.get("ref_text")
    if not isinstance(ref_text, str) or not ref_text.strip():
        raise ValueError("ref_text must be a non-empty string")
    expected = meta.get("reference_sha256")
    if not isinstance(expected, str) or _sha256_file(ref_path) != expected.lower():
        raise ValueError("reference_sha256 does not match the reference audio")
    model = meta.get("model")
    if not isinstance(model, str) or not model:
        model = DESIGNED_MODEL_DEFAULT
    lang = meta.get("lang_code")
    if not isinstance(lang, str) or not lang:
        lang = "english"
    effect = meta.get("output_effect")
    if effect is not None:
        if effect != FULL_ISOLATION:
            raise ValueError("unknown designed voice output effect")
        # No hub lookup on this opt-in route. The operator supplies a local
        # model snapshot and keeps its private reference inside the voice dir.
        model_path = Path(model).expanduser()
        if (not model_path.is_absolute() or not model_path.is_dir()
                or not (model_path / "config.json").is_file()):
            raise ValueError("Full Isolation requires a local model snapshot")
        if sub.is_symlink() or ref_path.resolve().parent != sub.resolve():
            raise ValueError("Full Isolation reference escapes the voice directory")
        model = str(model_path.resolve())
    desc = meta.get("description")
    return DesignedVoice(voice=voice, model=model, ref_audio=ref_path, ref_text=ref_text,
                         lang_code=lang, description=desc if isinstance(desc, str) else "",
                         output_effect=effect)


def discover_designed_voices(base: Path) -> dict[str, DesignedVoice]:
    """Stdlib only; never imports mlx; never raises."""
    found: dict[str, DesignedVoice] = {}
    try:
        subs = sorted(p for p in Path(base).iterdir() if p.is_dir())
    except OSError:
        return found
    for sub in subs:
        if not (sub / VOICE_FILE).exists():
            continue
        try:
            v = _load_voice_dir(sub)
        except Exception as exc:  # noqa: BLE001 - discovery must never raise
            log.warning("designed voice %s skipped: %s", sub.name, exc)
            continue
        found[v.voice] = v
    return found


def _default_load_model(repo: str) -> Any:
    from mlx_audio.tts.utils import load_model
    return load_model(repo)


def _default_load_reference(path: str) -> Any:
    from mlx_audio.utils import load_audio
    return load_audio(path, sample_rate=SAMPLE_RATE)


def _default_load_isolation(spec: DesignedVoice) -> Any:
    from full_isolation import PreparedIsolation

    helper = Path(sys.executable).parent / "mortimer-full-isolation-pitch"
    return PreparedIsolation(spec.ref_audio.parent, helper, stop=threading.Event())


def _default_seed(value: int) -> None:
    """MLX keeps its random state per thread, so call this on the worker."""
    import mlx.core as mx
    mx.random.seed(value)


class Preview(NamedTuple):
    settings: dict[str, Any]
    seed: int
    key: tuple
    take: list | None  # the cached raw recording, if there is one


class DesignedVoiceEngine:
    """Qwen3-TTS Base voice cloning. All MLX work runs on one thread."""

    name = "qwen3-tts"

    def __init__(self, voices: dict[str, DesignedVoice], *, load_model=None,
                 load_reference=None, load_isolation=None, seed=None,
                 store: tuning.TuningStore | None = None):
        self._voices = dict(voices)
        self._load_model = load_model or _default_load_model
        self._load_reference = load_reference or _default_load_reference
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="designed-tts")
        self._states: dict[str, str] = {v: "cold" for v in self._voices}
        self._models: dict[str, Any] = {}
        self._refs: dict[str, Any] = {}
        self._effects: dict[str, Any] = {}
        self._load_isolation = load_isolation or _default_load_isolation
        self._turn: asyncio.Future | None = None
        self._stop: threading.Event | None = None
        self._pending: set[Any] = set()
        self._speed_logged = False
        self.store = store
        self._seed = seed or _default_seed
        self._takes = tuning.TakeCache()
        self._model_defaults: dict[str, Any] = {}
        self._queue: asyncio.Queue | None = None
        self._turn_is_preview = False
        self._live_waiting = 0

    def voices(self) -> list[str]:
        return sorted(self._voices)

    def states(self) -> dict[str, str]:
        return dict(self._states)

    def _load(self, voice: str) -> None:
        spec = self._voices[voice]
        try:
            if spec.output_effect == FULL_ISOLATION:
                self._effects[voice] = self._load_isolation(spec)
            model = self._models.get(spec.model)
            if model is None:
                model = self._load_model(spec.model)
                self._models[spec.model] = model
                self._model_defaults[spec.model] = tuning.model_defaults(model)
            self._refs[voice] = self._load_reference(str(spec.ref_audio))
            self._states[voice] = "ready"
            log.info("designed voice %s ready", voice)
        except Exception as exc:  # noqa: BLE001
            if spec.output_effect == FULL_ISOLATION:
                # Local assets and transcript must not end up in logs or /health.
                log.warning("Full Isolation voice failed to load (%s)", type(exc).__name__)
                self._states[voice] = "failed: local voice or effects unavailable"
            else:
                log.exception("designed voice %s failed to load", voice)
                self._states[voice] = f"failed: {exc}"

    def warm(self, voice: str) -> str:
        state = self._states[voice]
        if state == "cold" or state.startswith("failed"):
            self._states[voice] = "loading"
            fut = asyncio.get_running_loop().run_in_executor(self._executor, self._load, voice)
            self._pending.add(fut)
            fut.add_done_callback(self._pending.discard)
            return "loading"  # the worker may already have finished; report the start
        return state

    def _kind(self, voice: str) -> str:
        effect = self._voices[voice].output_effect
        return tuning.ISOLATION if effect == FULL_ISOLATION else tuning.DESIGNED

    def _helper_can_tune(self, voice: str) -> bool | None:
        """None: this voice has no pitch helper, or it is not loaded yet."""
        effects = self._effects.get(voice)
        return None if effects is None else bool(getattr(effects, "can_tune_pitch", False))

    def tunable(self) -> dict[str, dict[str, Any]]:
        return {v: {"kind": self._kind(v), "state": self._states[v],
                    "helper_can_tune": self._helper_can_tune(v),
                    "model_defaults": self._model_defaults.get(self._voices[v].model)}
                for v in self.voices()}

    # ---- one worker, two kinds of work: live speech always beats a preview

    def _busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    @property
    def speaking(self) -> bool:
        return self._live_waiting > 0 or (self._busy() and not self._turn_is_preview)

    def cancel_preview(self, reason: str = "speaking") -> None:
        if not (self._busy() and self._turn_is_preview) or self._stop.is_set():
            return
        self._stop.set()  # the worker stops at its next chunk
        # A stopped worker posts nothing more, so tell the listener here.
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(("error", VoiceNotReady(reason)))

    async def _claim_worker(self, preview: bool) -> None:
        """Return once the worker is free. No await may come between this and
        starting the turn, or two callers could both think it is theirs."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PREEMPT_WAIT_S
        waiting = 0 if preview else 1
        self._live_waiting += waiting
        try:
            while self._busy():
                if preview and self.speaking:
                    raise VoiceNotReady("speaking")
                if not self._turn_is_preview:
                    raise VoiceNotReady("busy")
                self.cancel_preview("replaced" if preview else "speaking")
                left = deadline - loop.time()
                if left <= 0:
                    raise VoiceNotReady("busy")
                await asyncio.wait({self._turn}, timeout=left)
        finally:
            self._live_waiting -= waiting

    def stream(self, text: str, voice: str, speed: float | None) -> AsyncIterator[bytes]:
        if speed not in (None, 1.0) and not self._speed_logged:
            self._speed_logged = True
            log.debug("designed voices ignore speed (got %s)", speed)
        return self._speak(text, voice, None)

    def preview(self, text: str, voice: str, settings: dict[str, Any],
                seed: int) -> tuple[bool, AsyncIterator[bytes]]:
        """(came from the cache, audio). Raises before any work if it cannot."""
        state = self._states[voice]
        if state == "cold":
            state = self.warm(voice)
        if state.startswith("failed"):
            # Loading takes the one worker, and with it live speech on the other
            # designed voices. Trying again is for /warm, when someone asks.
            raise VoiceNotReady("failed")
        if state != "ready":
            raise VoiceNotReady(state)
        if self._helper_can_tune(voice) is False and any(
                key in settings for key in tuning.HELPER_IDS):
            raise HelperTooOld()
        if self.speaking:
            raise VoiceNotReady("speaking")
        key = tuning.TakeCache.key(self._kind(voice), voice, text, seed, settings)
        take = self._takes.get(key)
        return take is not None, self._speak(text, voice, Preview(settings, seed, key, take))

    def _model_audio(self, spec: DesignedVoice, text: str, settings: dict[str, Any],
                     stop: threading.Event) -> Iterator[Any]:
        """Raw float audio from the model. Closing this closes the model's generator."""
        import numpy as np  # lazy: only the real engine path needs it

        gen = self._models[spec.model].generate(
            text=text, ref_audio=self._refs[spec.voice], ref_text=spec.ref_text,
            lang_code=spec.lang_code, stream=True,
            streaming_interval=STREAMING_INTERVAL_S,
            **tuning.generate_args(settings),
        )
        try:
            for result in gen:
                if stop.is_set():
                    return
                rate = int(result.sample_rate)
                if rate != SAMPLE_RATE:
                    raise RuntimeError(f"qwen3-tts returned {rate} Hz, expected {SAMPLE_RATE}")
                yield np.array(result.audio, dtype=np.float32).reshape(-1)
        finally:
            close = getattr(gen, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    def _unseed(self) -> None:
        """Live speech varies from take to take today; keep it that way."""
        try:
            self._seed(int.from_bytes(os.urandom(4), "little"))
        except Exception as exc:  # noqa: BLE001 - the preview itself was fine
            log.warning("could not reseed after a preview (%s)", type(exc).__name__)

    async def _speak(self, text: str, voice: str,
                     preview: Preview | None) -> AsyncIterator[bytes]:
        state = self._states[voice]
        if state != "ready":
            raise VoiceNotReady(self.warm(voice))
        await self._claim_worker(preview is not None)
        spec = self._voices[voice]
        effects = self._effects.get(voice)
        # Read once: a sentence never changes settings halfway through.
        if preview is not None:
            settings = preview.settings
        else:
            settings = self.store.get(voice, self._kind(voice)) if self.store else {}
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        stop = self._stop = threading.Event()
        self._queue = queue
        self._turn_is_preview = preview is not None

        def put(kind: str, value: Any = None) -> None:
            if stop.is_set():
                return
            coro = queue.put((kind, value))
            try:
                pending = asyncio.run_coroutine_threadsafe(coro, loop)
            except RuntimeError:
                coro.close()
                return
            while not stop.is_set():
                try:
                    pending.result(timeout=0.05)
                    return
                except WorkerTimeout:
                    pass
            pending.cancel()

        def open_effects(chosen: dict[str, Any]):
            from contextlib import nullcontext

            if effects is None:
                return nullcontext()
            return effects.stream(stop, chosen) if chosen else effects.stream(stop)

        seeded = False
        spoke = False  # audio was handed over; from here on nothing can be redone

        def send(pcm: bytes) -> None:
            nonlocal spoke
            spoke = True
            put("chunk", pcm)

        def say(chosen: dict[str, Any]) -> None:
            nonlocal seeded
            source = None
            heard: list = []
            try:
                has_source_audio = False
                with open_effects(chosen) as effect:
                    if preview is not None and preview.take is not None:
                        source = iter(preview.take)
                    else:
                        if preview is not None:
                            seeded = True
                            self._seed(preview.seed)
                        source = self._model_audio(spec, text, chosen, stop)
                    while not stop.is_set():
                        try:
                            audio = next(source)
                        except StopIteration:
                            if preview is not None and not stop.is_set():
                                self._takes.put(preview.key, heard)
                            break
                        if stop.is_set():
                            break
                        if preview is not None:
                            heard.append(audio)
                        if effect is None:
                            # A zero-length result must not become a chunk: the
                            # HTTP layer sends 200 on the first chunk whatever
                            # its length, and a 200 with no audio is silence the
                            # bot cannot tell from success. With no chunk at
                            # all it answers 500 and the bot falls back.
                            if len(audio):
                                send(tuning.to_pcm(audio, chosen))
                        elif len(audio):
                            has_source_audio = True
                            for pcm in effect.feed(audio):
                                send(pcm)
                    if effect is not None and not stop.is_set():
                        # An effects tail alone must not turn an empty model
                        # result into successful audio and suppress fallback.
                        if not has_source_audio:
                            raise RuntimeError("designed voice produced no audio")
                        for pcm in effect.finish():
                            send(pcm)
            finally:
                close = getattr(source, "close", None)
                if close is not None:
                    close()

        def second_chance() -> bool:
            return preview is None and bool(settings) and not spoke and not stop.is_set()

        def produce() -> None:
            try:
                reason = "no audio"
                try:
                    say(settings)
                except Exception as exc:  # noqa: BLE001 - re-raised unless there is a second go
                    if not second_chance():
                        raise
                    reason = type(exc).__name__
                if second_chance():
                    # Saved settings that break the voice must not leave every
                    # sentence to the fallback voice: use the original sound.
                    try:
                        say({})
                    finally:
                        if spoke:  # so it was the settings, not the voice
                            self.store.note_failure(voice, self._kind(voice), settings, reason)
                elif preview is None and settings and spoke and not stop.is_set():
                    self.store.note_success(voice, self._kind(voice), settings)
            except Exception as exc:  # noqa: BLE001 - surfaced to the consumer
                if effects is not None and not stop.is_set():
                    log.warning("Full Isolation synthesis failed (%s)", type(exc).__name__)
                put("error", exc if effects is None else VoiceNotReady("local synthesis failed"))
            finally:
                if seeded:
                    self._unseed()
                put("done")

        turn = self._turn = loop.run_in_executor(self._executor, produce)
        try:
            while True:
                kind, value = await queue.get()
                if kind == "chunk":
                    yield value
                elif kind == "error":
                    raise value
                else:
                    await asyncio.shield(turn)
                    return
        finally:
            stop.set()  # Client gone: discard buffered audio and do not flush.

    def shutdown(self) -> None:
        if self._stop is not None:
            self._stop.set()
        self._executor.shutdown(wait=False, cancel_futures=True)


class CombinedEngine:
    """Kokoro (default, fallback) plus designed voices addressed as designed:<name>."""

    reads_saved_pace = True

    def __init__(self, kokoro: Engine, designed: DesignedVoiceEngine):
        self._kokoro = kokoro
        self._designed = designed
        self.name = f"{kokoro.name}+qwen3-tts"
        self.store = designed.store

    def voices(self) -> list[str]:
        return list(self._kokoro.voices()) + sorted(self._designed.voices())

    def stream(self, text: str, voice: str, speed: float | None) -> AsyncIterator[bytes]:
        self._cancel_previews("speaking")
        if voice.startswith(DESIGNED_PREFIX):
            return self._designed.stream(text, voice, speed)
        return _open_stream(self._kokoro, text, voice, speed)

    def _cancel_previews(self, reason: str) -> None:
        for engine in (self._kokoro, self._designed):
            cancel = getattr(engine, "cancel_preview", None)
            if cancel is not None:
                cancel(reason)

    def preview(self, text: str, voice: str, settings: dict[str, Any],
                seed: int) -> tuple[bool, AsyncIterator[bytes]]:
        if getattr(self._kokoro, "speaking", False) or self._designed.speaking:
            raise VoiceNotReady("speaking")
        designed = voice.startswith(DESIGNED_PREFIX)
        engine, other = ((self._designed, self._kokoro) if designed
                         else (self._kokoro, self._designed))
        started = engine.preview(text, voice, settings, seed)
        cancel = getattr(other, "cancel_preview", None)
        if cancel is not None:
            cancel("replaced")
        return started

    def tunable(self) -> dict[str, dict[str, Any]]:
        return {**getattr(self._kokoro, "tunable", dict)(), **self._designed.tunable()}

    def warm(self, voice: str) -> str:
        if voice.startswith(DESIGNED_PREFIX):
            return self._designed.warm(voice)
        return "ready"

    def designed_states(self) -> dict[str, str]:
        return self._designed.states()

    def shutdown(self) -> None:
        self._designed.shutdown()


def _bad(message: str, status: int = 400, **extra: Any) -> web.Response:
    return web.json_response({"ok": False, "error": message, **extra}, status=status)


async def health(request: web.Request) -> web.Response:
    engine: Engine = request.app[ENGINE_KEY]
    payload: dict[str, Any] = {"ok": True, "engine": engine.name, "sample_rate": SAMPLE_RATE}
    states_fn = getattr(engine, "designed_states", None)
    if states_fn is not None:
        states = states_fn()
        if states:
            payload["designed"] = states
    return web.json_response(payload)


async def voices(request: web.Request) -> web.Response:
    engine: Engine = request.app[ENGINE_KEY]
    return web.json_response({"voices": engine.voices(), "sample_rate": SAMPLE_RATE})


def _parse(body: Any, known: list[str]) -> tuple[str, str, float | None] | web.Response:
    if not isinstance(body, dict):
        return _bad("body must be a JSON object")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return _bad("text must be a non-empty string")
    if len(text) > MAX_TEXT_CHARS:
        return _bad(f"text longer than {MAX_TEXT_CHARS} characters")
    voice = body.get("voice")
    if not isinstance(voice, str) or not voice:
        return _bad("voice is required (see GET /voices)")
    if voice not in known:
        return _bad(f"unknown voice {voice!r}", voices=known)
    if "speed" not in body:
        return text, voice, None  # not the same as 1.0: the saved pace may apply
    speed = body["speed"]
    if isinstance(speed, bool) or not isinstance(speed, (int, float)):
        return _bad("speed must be a number")
    if not MIN_SPEED <= float(speed) <= MAX_SPEED:
        return _bad(f"speed must be between {MIN_SPEED} and {MAX_SPEED}")
    return text, voice, float(speed)


async def synthesize(request: web.Request) -> web.StreamResponse:
    engine: Engine = request.app[ENGINE_KEY]
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _bad("body is not valid JSON")
    parsed = _parse(body, engine.voices())
    if isinstance(parsed, web.Response):
        return parsed
    text, voice, speed = parsed
    return await _send_audio(request, _open_stream(engine, text, voice, speed), voice)


async def _send_audio(request: web.Request, gen: AsyncIterator[bytes], voice: str,
                      extra_headers: dict[str, str] | None = None,
                      preview: bool = False) -> web.StreamResponse:
    resp = web.StreamResponse(
        headers={"Content-Type": "application/octet-stream",
                 "X-Sample-Rate": str(SAMPLE_RATE), **(extra_headers or {})})
    started = False
    try:
        async for chunk in gen:
            if not started:
                await resp.prepare(request)  # headers go out with the first audio
                started = True
            await resp.write(chunk)
    except VoiceNotReady as exc:
        if started:  # No fallback after sending audio.
            if request.transport is not None:
                request.transport.close()
            return resp
        if preview:
            return _preview_refused(voice, exc)
        return _bad(f"voice {voice!r} is not ready ({exc.state}); it is loading, try again",
                    status=503, state=exc.state)
    except (ConnectionResetError, ConnectionError):
        # The bot hung up (barge-in). Stop synthesizing; nothing to report.
        log.info("client disconnected mid-synthesis; stopped")
        return resp
    except Exception as exc:  # engine failure
        if preview:  # the message could quote the sentence; name only the kind
            log.warning("preview failed (%s)", type(exc).__name__)
        else:
            log.exception("synthesis failed")
        if not started:
            reason = type(exc).__name__ if preview else exc
            return _bad(f"synthesis failed: {reason}", status=500)
        # Audio already left; the only honest signal left is to cut the stream.
        if request.transport is not None:
            request.transport.close()
        return resp
    finally:
        aclose = getattr(gen, "aclose", None)
        if aclose is not None:
            await aclose()
    if not started:
        return _bad("engine produced no audio", status=500)
    await resp.write_eof()
    return resp


async def warm(request: web.Request) -> web.Response:
    engine: Engine = request.app[ENGINE_KEY]
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _bad("body is not valid JSON")
    if not isinstance(body, dict):
        return _bad("body must be a JSON object")
    voice = body.get("voice")
    if not isinstance(voice, str) or not voice:
        return _bad("voice is required (see GET /voices)")
    known = engine.voices()
    if voice not in known:
        return _bad(f"unknown voice {voice!r}", voices=known)
    warm_fn = getattr(engine, "warm", None)
    state = warm_fn(voice) if warm_fn is not None else "ready"
    return web.json_response({"ok": True, "voice": voice, "state": state})


# --------------------------------------------------------------------------
# Tuning
# --------------------------------------------------------------------------

_PREVIEW_REFUSALS = {
    "speaking": "Mortimer is speaking; try the preview again when he has finished",
    "replaced": "a newer preview took over",
    "busy": "the voice is still finishing something else; try again",
    "loading": "the voice is still loading; try again in a moment",
    "failed": "the voice could not be loaded; POST /warm to try again",
}


def _preview_refused(voice: str, exc: VoiceNotReady) -> web.Response:
    message = _PREVIEW_REFUSALS.get(exc.state, f"voice {voice!r} is not ready ({exc.state})")
    return _bad(message, status=503, state=exc.state)


async def _tune_body(request: web.Request) -> tuple[Any, dict[str, Any], str, str] | web.Response:
    """(engine, body, voice, kind) for the /tune routes that name a voice."""
    engine: Any = request.app[ENGINE_KEY]
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        return _bad("body is not valid JSON")
    if not isinstance(body, dict):
        return _bad("body must be a JSON object")
    voice = body.get("voice")
    known = getattr(engine, "tunable", dict)()
    if not isinstance(voice, str) or voice not in known:
        return _bad("voice is required and must be one of GET /tune/state")
    return engine, body, voice, known[voice]["kind"]


TUNE_PAGE = HERE / "tune.html"
TUNE_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    # One self-contained file that talks only to this service.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}


async def tune_page(request: web.Request) -> web.Response:
    page = await asyncio.to_thread(TUNE_PAGE.read_text, encoding="utf-8")
    return web.Response(text=page, content_type="text/html", charset="utf-8",
                        headers=TUNE_PAGE_HEADERS)


def _voice_warning(store: Any, voice: str, helper_can_tune: bool | None) -> str | None:
    parts = [HELPER_TOO_OLD] if helper_can_tune is False else []
    if store and store.failed(voice):
        parts.append(SAVED_FAILED)
    return " ".join(parts) or None


async def tune_state(request: web.Request) -> web.Response:
    engine: Any = request.app[ENGINE_KEY]
    store = getattr(engine, "store", None)
    voices_ = []
    for voice, info in getattr(engine, "tunable", dict)().items():
        voices_.append({
            "voice": voice, **info,
            "controls": [c.as_json() for c in tuning.controls_for(info["kind"])],
            "saved": store.get(voice, info["kind"]) if store else {},
            "warning": _voice_warning(store, voice, info["helper_can_tune"]),
        })
    return web.json_response({
        "ok": True, "sample_rate": SAMPLE_RATE, "can_save": store is not None,
        "max_text_chars": MAX_PREVIEW_CHARS,
        "seed": {"min": 0, "max": MAX_SEED, "default": DEFAULT_SEED},
        "warning": store.warning() if store else None,
        "voices": voices_,
    })


async def tune_preview(request: web.Request) -> web.StreamResponse:
    parsed = await _tune_body(request)
    if isinstance(parsed, web.Response):
        return parsed
    engine, body, voice, kind = parsed
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return _bad("text must be a non-empty string")
    if len(text) > MAX_PREVIEW_CHARS:
        return _bad(f"text longer than {MAX_PREVIEW_CHARS} characters")
    seed = body.get("seed", DEFAULT_SEED)
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        return _bad(f"seed must be a whole number from 0 to {MAX_SEED}")
    try:
        settings = tuning.validate(kind, body.get("settings", {}))
        cached, gen = engine.preview(text, voice, settings, seed)
    except ValueError as exc:
        return _bad(str(exc))
    except HelperTooOld as exc:
        return _bad(str(exc), status=409)
    except VoiceNotReady as exc:
        return _preview_refused(voice, exc)
    return await _send_audio(request, gen, voice,
                             {"X-Tune-Cached": "1" if cached else "0"}, preview=True)


async def tune_save(request: web.Request) -> web.Response:
    parsed = await _tune_body(request)
    if isinstance(parsed, web.Response):
        return parsed
    engine, body, voice, kind = parsed
    if engine.store is None:
        return _bad("this service is running without a settings file", status=409)
    try:
        if request.method == "DELETE":
            await asyncio.to_thread(engine.store.reset, voice)
            saved: dict[str, Any] = {}
        else:
            saved = await asyncio.to_thread(engine.store.save, voice, kind, body.get("settings"))
    except ValueError as exc:
        return _bad(str(exc))
    except OSError as exc:
        log.warning("could not write the tuning file (%s)", type(exc).__name__)
        return _bad("the settings could not be saved; nothing was changed", status=500)
    too_old = (engine.tunable()[voice]["helper_can_tune"] is False
               and any(key in saved for key in tuning.HELPER_IDS))
    return web.json_response({"ok": True, "voice": voice, "saved": saved,
                              "warning": HELPER_TOO_OLD if too_old else None})


# --------------------------------------------------------------------------
# Who may call
# --------------------------------------------------------------------------

_LOOPBACK_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?", re.IGNORECASE)


def _refusal(request: web.Request) -> str | None:
    """Why this request must not be served, or None.

    Listening on 127.0.0.1 does not keep web pages out: any site open in a
    browser on this Mac can post here. Same rules as jarvis/request_guard.py,
    which this service's own environment cannot import. The bot and curl send
    only a Host header and pass.
    """
    hosts = request.headers.getall("Host", [])
    if len(hosts) != 1 or not _LOOPBACK_HOST.fullmatch(hosts[0]):
        return "host is not this machine"
    for origin in request.headers.getall("Origin", []):
        if origin.lower() != f"http://{hosts[0].lower()}":
            return "origin not allowed"
    for site in request.headers.getall("Sec-Fetch-Site", []):
        if site.lower() not in ("same-origin", "none") and not _opens_the_page(request):
            return "request came from another site"
    return None


def _opens_the_page(request: web.Request) -> bool:
    """Someone clicked a link to the tuning page. The page opens in a tab of its
    own, where the site with the link can neither read nor press anything; in a
    frame the destination would be "iframe", and that stays refused."""
    return (request.method in ("GET", "HEAD") and request.path == "/tune"
            and request.headers.getall("Sec-Fetch-Mode", []) == ["navigate"]
            and request.headers.getall("Sec-Fetch-Dest", []) == ["document"])


@web.middleware
async def guard(request: web.Request, handler: Any) -> web.StreamResponse:
    refusal = _refusal(request)
    if refusal is not None:
        log.warning("request refused: %s (%s %r)", refusal, request.method, request.path)
        return _bad(f"forbidden - {refusal}", status=403)
    if (request.path.startswith("/tune/") and request.method not in ("GET", "HEAD", "OPTIONS")
            and request.content_type != "application/json"):
        return _bad("send Content-Type: application/json", status=415)
    return await handler(request)


def make_app(engine: Engine) -> web.Application:
    app = web.Application(middlewares=[guard])
    app[ENGINE_KEY] = engine
    app.router.add_post("/warm", warm)
    app.router.add_get("/health", health)
    app.router.add_get("/voices", voices)
    app.router.add_post("/synthesize", synthesize)
    app.router.add_get("/tune", tune_page)
    app.router.add_get("/tune/state", tune_state)
    app.router.add_post("/tune/preview", tune_preview)
    app.router.add_put("/tune/settings", tune_save)
    app.router.add_delete("/tune/settings", tune_save)
    return app


def model_paths() -> tuple[Path, Path]:
    model = os.environ.get("MORTIMER_SPEECH_MODEL")
    voices_ = os.environ.get("MORTIMER_SPEECH_VOICES")
    base = Path(os.environ.get("MORTIMER_SPEECH_MODEL_DIR", str(DEFAULT_MODEL_DIR)))
    return (Path(model) if model else base / MODEL_FILE,
            Path(voices_) if voices_ else base / VOICES_FILE)


def download(model_path: Path, voices_path: Path) -> None:
    for url, dest in ((MODEL_URL, model_path), (VOICES_URL, voices_path)):
        if dest.exists():
            print(f"already present: {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        print(f"downloading {url} -> {dest}")
        urllib.request.urlretrieve(url, tmp)  # noqa: S310 (fixed https URL above)
        tmp.replace(dest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mortimer local speech service")
    parser.add_argument("--download", action="store_true",
                        help="fetch the Kokoro model and voices files, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    model_path, voices_path = model_paths()
    if args.download:
        download(model_path, voices_path)
        return 0
    missing = [str(p) for p in (model_path, voices_path) if not p.exists()]
    if missing:
        print("Kokoro files missing: " + ", ".join(missing) +
              "\nRun: python mortimer_speech.py --download", file=sys.stderr)
        return 1
    port = int(os.environ.get("MORTIMER_SPEECH_PORT", DEFAULT_PORT))
    store = tuning.TuningStore(TUNING_FILE)
    engine: Any = KokoroEngine(model_path, voices_path, store)
    designed = discover_designed_voices(designed_dir())
    if designed:
        engine = CombinedEngine(engine, DesignedVoiceEngine(designed, store=store))
        log.info("%d designed voice(s) found: %s", len(designed), ", ".join(sorted(designed)))
    log.info("serving on %s:%d (%d voices)", HOST, port, len(engine.voices()))
    app = make_app(engine)
    if designed:
        async def _warm_all(_app: web.Application) -> None:
            for v in sorted(designed):
                engine.warm(v)

        async def _shutdown(_app: web.Application) -> None:
            engine.shutdown()

        app.on_startup.append(_warm_all)
        app.on_cleanup.append(_shutdown)
    web.run_app(app, host=HOST, port=port, print=None, handler_cancellation=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
