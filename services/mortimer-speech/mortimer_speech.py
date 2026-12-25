"""Mortimer local speech service (WS-44, closure plan 10.5).

A tiny HTTP server that runs Kokoro (kokoro-onnx) in its own process and
environment so the bot can keep numpy==1.26.4. It listens on 127.0.0.1 only
(the host is deliberately not configurable) and speaks raw audio:

  GET  /health      -> {"ok": true, "engine": ..., "sample_rate": 24000}
  GET  /voices      -> {"voices": [...], "sample_rate": 24000}
  POST /warm        -> body {"voice"}; starts loading a designed voice
                       (see "Designed voices" below); never blocks.
  POST /synthesize  -> body {"text", "voice", "speed"?, "tune"?, "preview"?};
                       the response is raw 16-bit signed little-endian mono
                       PCM at 24000 Hz, streamed one chunk per phrase as
                       Kokoro produces it. Header X-Sample-Rate repeats the
                       rate. "preview": true marks a tuning-tab preview: for a
                       designed voice it is seeded, sent whole, and gives way
                       to live speech (503 state "busy"); Kokoro ignores it.
  GET  /tuning      -> saved per-voice settings, defaults, ranges, and which
                       knobs each voice has (see tuning.py). A designed
                       voice's row carries its own "ranges" and "notes".
  PUT  /tuning/{voice} -> replace and save one voice's settings.
  GET  /compare/{voice} -> a designed voice's comparison clip as raw PCM, for
                       the tuning tab to play beside the voice (see below).

POST /synthesize, POST /warm and PUT /tuning refuse any request with an
Origin header (403): browsers send one, the bot and the native app do not.

Voice tuning (optional): a voice's saved settings (tuning.json, see
tuning.py) apply to every request for it that does not override them, so the
live bot, which sends only {text, voice}, picks a save up on its next
sentence. With no settings file the output is byte-for-byte what it was.
A designed voice whose saved settings fail before any audio speaks that
sentence with its original sound, not the fallback voice.

Designed voices (optional): a Qwen3-TTS Base model (mlx-audio, Apple silicon)
conditioned on a reference WAV that was generated locally by VoiceDesign. Each
lives in models/designed/<name>/voice.json and is offered as "designed:<name>".
Kokoro stays the default and the fallback; with none installed nothing changes.

Such a voice may name a comparison clip in voice.json: "compare": {"audio":
"compare.wav", "text": what it says, "label": its name}. It is only ever
played for the person tuning the voice. It never reaches a model.

Nothing here imports the bot. The engine is injected into `make_app`, so the
request handling is testable with a fake engine and no Kokoro installed.

    python mortimer_speech.py --download   # fetch model + voices files
    python mortimer_speech.py              # serve on 127.0.0.1:7863
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import sys
import threading
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor, TimeoutError as WorkerTimeout
from pathlib import Path
from typing import Any, AsyncIterator, NamedTuple, Protocol

from aiohttp import web

log = logging.getLogger("mortimer_speech")

HOST = "127.0.0.1"  # fixed on purpose: this service is never reachable off-box
DEFAULT_PORT = 7863
SAMPLE_RATE = 24000  # Kokoro's native rate; no resampling happens here
MAX_TEXT_CHARS = 5000
MIN_SPEED, MAX_SPEED = 0.5, 2.0

HERE = Path(__file__).resolve().parent
DEFAULT_MODEL_DIR = HERE / "models"
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_URL = _RELEASE + MODEL_FILE
VOICES_URL = _RELEASE + VOICES_FILE


DESIGNED_PREFIX = "designed:"
DEFAULT_DESIGNED_DIR = HERE / "models" / "designed"
DESIGNED_MODEL_DEFAULT = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
VOICE_DESIGN_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16"
VOICE_FILE = "voice.json"
MAX_COMPARE_S = 30
STREAMING_INTERVAL_S = 0.32
FULL_ISOLATION = "full-isolation-v1"
# A tuning preview of a designed voice uses this seed, so moving one slider
# replays the same take; live speech stays unseeded (see _unseed).
PREVIEW_SEED = 1
# How long a live sentence waits for a preview to let go of the designed
# voice's one worker. The model stops between chunks (0.32 s of audio each).
PREEMPT_WAIT_S = 2.0

ENGINE_KEY: "web.AppKey[Any]" = web.AppKey("engine")
TUNING_KEY: "web.AppKey[Any]" = web.AppKey("tuning")


def _load_tuning_module() -> Any:
    """tuning.py sits beside this file. Loaded by path under a unique name so
    it works however this module was loaded (script, or by path in tests)."""
    name = "mortimer_speech_tuning"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / "tuning.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tuning = _load_tuning_module()


class Engine(Protocol):
    name: str

    def voices(self) -> list[str]: ...

    def stream(self, text: str, voice: str, speed: float) -> AsyncIterator[bytes]:
        """Yield int16 mono PCM chunks at SAMPLE_RATE.

        An engine that can mix voices sets ``supports_blend = True`` and also
        accepts ``blend=[(name, weight), ...]`` (weights summing to 1). The
        HTTP layer passes ``blend`` only when there is a mix to make, so an
        engine without it is called exactly as before.
        """
        ...


def lang_for_voice(voice: str) -> str:
    """Kokoro voice ids start with a language letter: a* American, b* British."""
    return "en-gb" if voice.startswith("b") else "en-us"


class KokoroEngine:
    name = "kokoro-onnx"

    def __init__(self, model_path: Path, voices_path: Path):
        import numpy as np  # numpy 2 lives in this service's venv only
        from kokoro_onnx import Kokoro

        self._np = np
        self._kokoro = Kokoro(str(model_path), str(voices_path))
        self._styles: dict[tuple[tuple[str, float], ...], Any] = {}
        # kokoro-onnx's create()/create_stream() take a voice name OR a style
        # array, and get_voice_style(name) returns the array (upstream
        # examples/with_blending.py). Its version is not pinned here, so the
        # mix is offered only when that method exists.
        self.supports_blend = callable(getattr(self._kokoro, "get_voice_style", None))

    def voices(self) -> list[str]:
        return sorted(self._kokoro.get_voices())

    def _style(self, blend: list[tuple[str, float]]) -> Any:
        key = tuple((n, round(float(w), 6)) for n, w in blend)
        style = self._styles.get(key)
        if style is None:
            np = self._np
            style = sum(float(w) * np.asarray(self._kokoro.get_voice_style(n), dtype=np.float32)
                        for n, w in blend).astype(np.float32)
            if len(self._styles) >= 16:
                self._styles.clear()
            self._styles[key] = style
        return style

    async def stream(self, text: str, voice: str, speed: float,
                     blend: list[tuple[str, float]] | None = None) -> AsyncIterator[bytes]:
        np = self._np
        style: Any = voice if blend is None else self._style(blend)
        async for samples, rate in self._kokoro.create_stream(
            text, voice=style, speed=speed, lang=lang_for_voice(voice)
        ):
            if rate != SAMPLE_RATE:  # never expected; fail loudly, not silently
                raise RuntimeError(f"kokoro returned {rate} Hz, expected {SAMPLE_RATE}")
            yield (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes()


# --------------------------------------------------------------------------
# Designed voices
# --------------------------------------------------------------------------


class CompareClip(NamedTuple):
    """A clip to hear beside a designed voice while tuning it. Played only."""
    audio: Path
    text: str
    label: str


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
    compare: "CompareClip | None" = None


def designed_dir() -> Path:
    return Path(os.environ.get("MORTIMER_SPEECH_DESIGNED_DIR", str(DEFAULT_DESIGNED_DIR)))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _load_compare(sub: Path, meta: Any) -> CompareClip | None:
    """The optional comparison clip. A bad one is left out with a warning: it
    must never cost Mortimer the voice itself."""
    if meta is None:
        return None
    try:
        name, text = meta["audio"], meta["text"].strip()
        label = str(meta.get("label") or "Sample").strip()[:40]
        path = sub / name
        if not text or "/" in name or "\\" in name or path.resolve().parent != sub.resolve():
            raise ValueError("bad text or file name")
        with wave.open(str(path)) as clip:
            if ((clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) != (1, 2, SAMPLE_RATE)
                    or not 0 < clip.getnframes() <= MAX_COMPARE_S * SAMPLE_RATE):
                raise ValueError(f"must be 16-bit mono at {SAMPLE_RATE} Hz, at most {MAX_COMPARE_S} s")
        return CompareClip(path, text[:500], label)
    except Exception as exc:  # noqa: BLE001 - optional extra
        log.warning("comparison clip for %s skipped (%s)", sub.name, type(exc).__name__)
        return None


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
                         output_effect=effect, compare=_load_compare(sub, meta.get("compare")))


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


class VoiceNotReady(Exception):
    def __init__(self, state: str):
        super().__init__(f"voice not ready ({state})")
        self.state = state


def _default_load_model(repo: str) -> Any:
    from mlx_audio.tts.utils import load_model
    from qwen_efficiency import prepare
    return prepare(load_model(repo, lazy=True), model_dir=repo)


def _default_load_reference(path: str) -> Any:
    from mlx_audio.utils import load_audio
    return load_audio(path, sample_rate=SAMPLE_RATE)


def _default_load_isolation(spec: DesignedVoice) -> Any:
    from full_isolation import PreparedIsolation

    helper = Path(sys.executable).parent / "mortimer-full-isolation-pitch"
    return PreparedIsolation(spec.ref_audio.parent, helper, stop=threading.Event())


def _default_seed(value: int) -> None:
    """MLX's sampler draws from mlx.core.random; seed it on the worker thread,
    the thread that then calls generate()."""
    import mlx.core as mx
    mx.random.seed(value)


class DesignedTune(NamedTuple):
    """What the HTTP layer hands a designed voice beyond {text, voice}.

    settings: only values that differ from today's sound (tuning.designed_settings).
    preview: a tuning-tab preview: seeded, and it gives way to live speech.
    saved: the settings came from the saved file, so a failure before any audio
      is retried once with the original sound, and ``report(ok, reason)`` is
      called on the event loop afterwards.
    """
    settings: dict
    preview: bool = False
    saved: bool = False
    report: Any = None


class DesignedVoiceEngine:
    """Qwen3-TTS Base voice cloning. All MLX work runs on one thread.

    One worker, two kinds of work: live speech always wins over a tuning
    preview. A live sentence that finds a preview running stops it (at the
    model's next chunk) and waits up to PREEMPT_WAIT_S; a preview that finds
    live speech is refused as busy. Two live sentences never wait for each
    other: the second is refused as busy, as before.
    """

    name = "qwen3-tts"

    def __init__(self, voices: dict[str, DesignedVoice], *, load_model=None,
                 load_reference=None, load_isolation=None, seed=None):
        self._voices = dict(voices)
        self._load_model = load_model or _default_load_model
        self._load_reference = load_reference or _default_load_reference
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="designed-tts")
        self._effects_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="designed-effects")
        self._states: dict[str, str] = {v: "cold" for v in self._voices}
        self._models: dict[str, Any] = {}
        self._refs: dict[str, Any] = {}
        self._effects: dict[str, Any] = {}
        self._load_isolation = load_isolation or _default_load_isolation
        self._turn: asyncio.Future | None = None
        self._stop: threading.Event | None = None
        self._pending: set[Any] = set()
        self._speed_logged = False
        self._seed = seed or _default_seed
        self._model_defaults: dict[str, Any] = {}
        self._queue: asyncio.Queue | None = None
        self._turn_is_preview = False
        self._live_waiting = 0

    def voices(self) -> list[str]:
        return sorted(self._voices)

    def states(self) -> dict[str, str]:
        return dict(self._states)

    def designed_info(self, voice: str) -> dict[str, Any]:
        """What GET /tuning and the request plan need to know about one voice."""
        spec = self._voices[voice]
        effects = self._effects.get(voice)
        return {
            "kind": tuning.designed_kind(spec.output_effect),
            "state": self._states[voice],
            # None: no pitch helper for this voice, or not loaded yet.
            "helper_can_tune": (None if effects is None
                                else bool(getattr(effects, "can_tune_pitch", False))),
            "model_defaults": self._model_defaults.get(spec.model),
            "compare": spec.compare,
        }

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

    # ---- live speech beats a preview

    def _busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    def cancel_preview(self) -> None:
        """Stop a running preview at the model's next chunk; its listener gets
        VoiceNotReady("busy") at once (a stopped worker posts nothing more)."""
        if not (self._busy() and self._turn_is_preview) or self._stop is None or self._stop.is_set():
            return
        self._stop.set()
        if self._queue is not None:
            while not self._queue.empty():
                self._queue.get_nowait()
            self._queue.put_nowait(("error", VoiceNotReady("busy")))

    async def _claim_worker(self, preview: bool) -> None:
        """Return once the worker is free. Nothing may await between this and
        starting the turn, or two callers could both think it is theirs.

        A running preview is stopped for live speech and for a newer preview
        (the tab replays on every slider release). A preview never waits for
        live speech, and live speech never waits for live speech.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PREEMPT_WAIT_S
        waiting = 0 if preview else 1
        self._live_waiting += waiting
        try:
            while self._busy():
                if not self._turn_is_preview or (preview and self._live_waiting):
                    raise VoiceNotReady("busy")
                self.cancel_preview()
                left = deadline - loop.time()
                if left <= 0:
                    raise VoiceNotReady("busy")
                await asyncio.wait({self._turn}, timeout=left)
            if preview and self._live_waiting:
                raise VoiceNotReady("busy")
        finally:
            self._live_waiting -= waiting

    def _unseed(self) -> None:
        """Live speech varies from take to take; a preview's fixed seed must
        not leak into the next live sentence."""
        try:
            self._seed(int.from_bytes(os.urandom(4), "little"))
        except Exception as exc:  # noqa: BLE001 - the preview itself was fine
            log.warning("could not reseed after a preview (%s)", type(exc).__name__)

    async def stream(self, text: str, voice: str, speed: float,
                     tune: DesignedTune | None = None) -> AsyncIterator[bytes]:
        state = self._states[voice]
        if state != "ready":
            raise VoiceNotReady(self.warm(voice))
        if speed != 1.0 and not self._speed_logged:
            self._speed_logged = True
            log.debug("designed voices ignore the request's speed (got %s)", speed)
        preview = tune is not None and tune.preview
        settings = dict(tune.settings) if tune is not None else {}
        retry = tune is not None and tune.saved and bool(settings) and not preview
        await self._claim_worker(preview)
        spec = self._voices[voice]
        model = self._models[spec.model]
        ref = self._refs[voice]
        effects = self._effects.get(voice)
        loop = asyncio.get_running_loop()
        # One model chunk can be prefetched while the effects run. Trade one
        # output queue slot for it so the overall lookahead stays bounded.
        queue: asyncio.Queue = asyncio.Queue(maxsize=1 if effects is not None else 2)
        stop = self._stop = threading.Event()
        self._queue = queue
        self._turn_is_preview = preview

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

        spoke = False  # audio was handed over; from here on nothing can be redone

        def send(pcm: bytes) -> None:
            nonlocal spoke
            spoke = True
            put("chunk", pcm)

        def open_effects(chosen: dict[str, Any]):
            from contextlib import nullcontext

            if effects is None:
                return nullcontext()
            params = tuning.isolation_params(chosen)
            # Today's call exactly when nothing applies to the effects.
            return effects.stream(stop) if params is None else effects.stream(stop, params)

        def say(chosen: dict[str, Any]) -> None:
            gen = None
            try:
                import numpy as np  # lazy: only the real engine path needs it

                has_source_audio = False
                with open_effects(chosen) as effect:
                    pending_effect = None

                    def feed_effect(audio):
                        for pcm in effect.feed(audio):
                            send(pcm)

                    def drain_effect():
                        nonlocal pending_effect
                        if pending_effect is not None:
                            work, pending_effect = pending_effect, None
                            work.result()

                    cancellable = getattr(model, "generate_cancellable", None)
                    generate = cancellable or model.generate
                    gen = generate(
                        text=text, ref_audio=ref, ref_text=spec.ref_text,
                        lang_code=spec.lang_code, stream=True,
                        streaming_interval=STREAMING_INTERVAL_S,
                        **({"stop": stop} if cancellable is not None else {}),
                        **tuning.generate_args(chosen),
                    )
                    results = iter(gen)
                    try:
                        while not stop.is_set():
                            try:
                                result = next(results)
                            except StopIteration:
                                break
                            # Previous effects may run during next(), but no
                            # second effects task can overlap their state.
                            drain_effect()
                            if stop.is_set():
                                break
                            rate = int(result.sample_rate)
                            if rate != SAMPLE_RATE:
                                raise RuntimeError(f"qwen3-tts returned {rate} Hz, expected {SAMPLE_RATE}")
                            audio = np.array(result.audio, dtype=np.float32).reshape(-1)
                            if effect is None:
                                # Empty results cannot count as successful PCM
                                # and suppress the client's Daniel fallback.
                                if len(audio):
                                    send(tuning.designed_pcm(audio, chosen))
                            elif len(audio):
                                has_source_audio = True
                                wait_for_first_audio = not spoke
                                pending_effect = self._effects_executor.submit(feed_effect, audio)
                                # First audio has priority over prefetch. Once
                                # it is sent, overlap the rest of the sentence.
                                if wait_for_first_audio:
                                    drain_effect()
                    finally:
                        # Drain valid preceding audio on model failure, as the
                        # serial path did; cancellation discards it via stop.
                        # Join before reset/close, retry, or the next voice turn.
                        drain_effect()
                    if effect is not None and not stop.is_set():
                        # An effects tail alone must not turn an empty model
                        # result into successful audio and suppress fallback.
                        if not has_source_audio:
                            raise RuntimeError("designed voice produced no audio")
                        for pcm in effect.finish():
                            send(pcm)
            finally:
                close = getattr(gen, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:  # noqa: BLE001
                        pass

        def report(ok: bool, reason: str) -> None:
            if tune is not None and tune.report is not None:
                loop.call_soon_threadsafe(tune.report, ok, reason)

        def produce() -> None:
            seeded = False
            try:
                if preview:
                    seeded = True
                    self._seed(PREVIEW_SEED)
                reason = "no audio"
                try:
                    say(settings)
                except Exception as exc:  # noqa: BLE001 - re-raised unless there is a second go
                    if not (retry and not spoke and not stop.is_set()):
                        raise
                    reason = type(exc).__name__
                if retry and not spoke and not stop.is_set():
                    # Saved settings that break the voice must not hand every
                    # sentence to the fallback voice: use the original sound.
                    say({})
                    if spoke:  # so it was the settings, not the voice
                        report(False, reason)
                elif retry and spoke and not stop.is_set():
                    report(True, "")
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
        self._effects_executor.shutdown(wait=False)


class CombinedEngine:
    """Kokoro (default, fallback) plus designed voices addressed as designed:<name>."""

    def __init__(self, kokoro: Engine, designed: DesignedVoiceEngine):
        self._kokoro = kokoro
        self._designed = designed
        self.name = f"{kokoro.name}+qwen3-tts"
        self.supports_blend = bool(getattr(kokoro, "supports_blend", False))

    def voices(self) -> list[str]:
        return list(self._kokoro.voices()) + sorted(self._designed.voices())

    def stream(self, text: str, voice: str, speed: float,
               blend: list[tuple[str, float]] | None = None,
               tune: DesignedTune | None = None) -> AsyncIterator[bytes]:
        if voice.startswith(DESIGNED_PREFIX):
            if tune is not None:
                return self._designed.stream(text, voice, speed, tune)
            return self._designed.stream(text, voice, speed)
        if blend is not None:
            return self._kokoro.stream(text, voice, speed, blend=blend)
        return self._kokoro.stream(text, voice, speed)

    def warm(self, voice: str) -> str:
        if voice.startswith(DESIGNED_PREFIX):
            return self._designed.warm(voice)
        return "ready"

    def designed_states(self) -> dict[str, str]:
        return self._designed.states()

    def designed_info(self, voice: str) -> dict[str, Any] | None:
        if voice not in self._designed.voices():
            return None
        return self._designed.designed_info(voice)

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


def _parse(body: Any, known: list[str]) -> tuple[str, str, float | None, Any] | web.Response:
    """(text, voice, speed or None when absent, tune or None when absent)."""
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
    speed = body.get("speed")
    if speed is not None:
        if isinstance(speed, bool) or not isinstance(speed, (int, float)):
            return _bad("speed must be a number")
        if not MIN_SPEED <= float(speed) <= MAX_SPEED:
            return _bad(f"speed must be between {MIN_SPEED} and {MAX_SPEED}")
        speed = float(speed)
    if "preview" in body and not isinstance(body["preview"], bool):
        return _bad("preview must be true or false")
    return text, voice, speed, body.get("tune")


def _kokoro_voices(engine: Engine) -> list[str]:
    return [v for v in engine.voices() if not v.startswith(DESIGNED_PREFIX)]


_blend_warned: set[str] = set()


class _Plan(NamedTuple):
    speed: float
    blend: list[tuple[str, float]] | None
    chain: Any
    designed: Any = None   # DesignedTune, or None for exactly today's call
    buffered: bool = False  # a designed-voice preview: send it whole (see synthesize)


def _designed_info(engine: Any, voice: str) -> dict[str, Any] | None:
    """None when this engine cannot tune designed voices (then they keep
    #570's behaviour: not tunable)."""
    fn = getattr(engine, "designed_info", None)
    return fn(voice) if fn is not None else None


def _saved_designed(store: Any, voice: str, kind: str, defaults: Any) -> dict[str, Any]:
    """A designed voice's saved settings, or {} (logged once) when invalid."""
    raw = store.raw(voice)
    if raw is None:
        return {}
    try:
        return tuning.designed_settings(kind, raw, defaults)
    except tuning.TuningError as exc:
        store.log_bad_designed(voice, str(exc))
        return {}


def _plan_designed(app: web.Application, engine: Engine, voice: str, body_speed: float | None,
                   tune: Any, preview: bool) -> _Plan | web.Response:
    speed = body_speed if body_speed is not None else 1.0  # designed voices ignore it
    info = _designed_info(engine, voice)
    if info is None:
        if tune not in (None, {}):
            return _bad(f"voice {voice!r} is not tunable ({tuning.DESIGNED_NOTE})")
        return _Plan(speed, None, None)
    kind, defaults = info["kind"], info["model_defaults"]
    store = app[TUNING_KEY]
    saved = _saved_designed(store, voice, kind, defaults)
    if tune is None:
        chosen = dict(saved)
    else:
        try:
            override = tuning.designed_settings(kind, tune, defaults)
        except tuning.TuningError as exc:
            return _bad(f"tune: {exc}")
        # The keys tune names replace the saved ones, even when set back to
        # today's sound (which designed_settings leaves out).
        named = set(tune) - {"blend"}
        chosen = {k: v for k, v in saved.items() if k not in named}
        chosen.update(override)
    chosen = tuning.drop_model_defaults(chosen, defaults)
    from_file = tune is None and bool(chosen)
    if not chosen and not preview:
        return _Plan(speed, None, None)  # exactly today's call

    used = dict(chosen)

    def report(ok: bool, reason: str) -> None:
        if ok:
            store.note_success(voice, used)
        else:
            store.note_failure(voice, used, reason)

    return _Plan(speed, None, None,
                 DesignedTune(chosen, preview=preview, saved=from_file,
                              report=report if from_file else None),
                 buffered=preview)


def _plan(app: web.Application, engine: Engine, voice: str, body_speed: float | None,
          tune: Any, preview: bool = False) -> _Plan | web.Response:
    """Saved settings for ``voice``, overridden by ``tune`` and a top-level
    ``speed`` (``tune.speed`` wins over both), then defaults."""
    if voice.startswith(DESIGNED_PREFIX):
        return _plan_designed(app, engine, voice, body_speed, tune, preview)
    known = _kokoro_voices(engine)
    blend_ok = bool(getattr(engine, "supports_blend", False))
    override: dict[str, Any] = {}
    if tune is not None:
        try:
            override = tuning.validate_entry(tune, kokoro_voices=known, blend_available=blend_ok)
        except tuning.TuningError as exc:
            return _bad(f"tune: {exc}")
    if body_speed is not None and "speed" not in override:
        override["speed"] = body_speed
    eff = tuning.merge(app[TUNING_KEY].get(voice), override)
    blend = None
    if eff["blend"]:
        if blend_ok:
            blend = tuning.normalised_blend(voice, eff["blend"], known)
        elif voice not in _blend_warned:
            _blend_warned.add(voice)
            log.warning("saved blend for %s ignored: this Kokoro install cannot blend", voice)
    speed, _step = tuning.plan_speed(eff["speed"], eff["pitch_cents"])
    chain = tuning.PostChain(eff) if tuning.needs_post(eff) else None
    return _Plan(speed, blend, chain)


async def _post_stream(source: AsyncIterator[bytes], chain: Any) -> AsyncIterator[bytes]:
    """Run the engine's chunks through the post chain, then flush its tail."""
    try:
        async for chunk in source:
            out = chain.process(chunk)
            if out:
                yield out
        tail = chain.finish()
        if tail:
            yield tail
    finally:
        aclose = getattr(source, "aclose", None)
        if aclose is not None:
            await aclose()


async def _buffered(source: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """All of ``source`` as one chunk, so a failure or a preview stopped by live
    speech is still an HTTP error, not a cut stream. The tab waits for the whole
    clip before playing it, so nothing is lost by holding it here."""
    try:
        chunks = [chunk async for chunk in source]
    finally:
        aclose = getattr(source, "aclose", None)
        if aclose is not None:
            await aclose()
    if chunks:
        yield b"".join(chunks)


def _from_a_browser(request: web.Request) -> bool:
    # Browsers send Origin on every cross-site POST, even a "simple" one that
    # needs no preflight; the bot (aiohttp), the native app (URLSession) and
    # local scripts send none.
    return "Origin" in request.headers


async def synthesize(request: web.Request) -> web.StreamResponse:
    if _from_a_browser(request):
        return _bad("speech can only be requested by Mortimer itself", status=403)
    engine: Engine = request.app[ENGINE_KEY]
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _bad("body is not valid JSON")
    parsed = _parse(body, engine.voices())
    if isinstance(parsed, web.Response):
        return parsed
    text, voice, body_speed, tune = parsed
    plan = _plan(request.app, engine, voice, body_speed, tune, body.get("preview") is True)
    if isinstance(plan, web.Response):
        return plan
    speed = plan.speed

    resp = web.StreamResponse(
        headers={"Content-Type": "application/octet-stream",
                 "X-Sample-Rate": str(SAMPLE_RATE)})
    if plan.designed is not None:
        gen = engine.stream(text, voice, speed, tune=plan.designed)
    elif plan.blend is None:
        gen = engine.stream(text, voice, speed)
    else:
        gen = engine.stream(text, voice, speed, blend=plan.blend)
    if plan.chain is not None:
        gen = _post_stream(gen, plan.chain)
    if plan.buffered:
        gen = _buffered(gen)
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
        return _bad(f"voice {voice!r} is not ready ({exc.state}); it is loading, try again",
                    status=503, state=exc.state)
    except (ConnectionResetError, ConnectionError):
        # The bot hung up (barge-in). Stop synthesizing; nothing to report.
        log.info("client disconnected mid-synthesis; stopped")
        return resp
    except Exception as exc:  # engine failure
        log.exception("synthesis failed")
        if not started:
            return _bad(f"synthesis failed: {exc}", status=500)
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
    if _from_a_browser(request):
        return _bad("voices can only be loaded by Mortimer itself", status=403)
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


def _designed_row(store: Any, voice: str, info: dict[str, Any] | None) -> tuple[dict, dict]:
    """(GET /tuning row, saved entry) for a designed voice. The row carries
    its own ranges and notes: its knobs share keys with Kokoro's where they
    mean the same place in the sound, but their defaults are Jarvis's own."""
    if info is None:
        return ({"voice": voice, "engine": "designed", "tunable": False, "knobs": [],
                 "note": tuning.DESIGNED_NOTE}, {})
    if info["state"] != "ready":
        return ({"voice": voice, "engine": "designed", "tunable": False, "knobs": [],
                 "note": tuning.DESIGNED_LOADING_NOTE.format(state=info["state"])}, {})
    kind, defaults = info["kind"], info["model_defaults"]
    helper = info["helper_can_tune"] if kind == tuning.ISOLATION else True
    knobs = tuning.designed_knobs(kind, helper_can_tune=helper, model_defaults=defaults)
    parts = []
    if kind == tuning.ISOLATION and helper is not True:
        parts.append(tuning.HELPER_TOO_OLD)
    if store.failed(voice):
        parts.append(tuning.SAVED_FAILED)
    entry = _saved_designed(store, voice, kind, defaults)
    return ({"voice": voice, "engine": "designed", "tunable": True, "knobs": knobs,
             "ranges": tuning.designed_ranges(knobs, defaults),
             "notes": {k: tuning.DESIGNED_NOTES[k] for k in knobs if k in tuning.DESIGNED_NOTES},
             "note": " ".join(parts) or None}, entry)


async def get_compare(request: web.Request) -> web.Response:
    if _from_a_browser(request):
        return _bad("clips can only be played by Mortimer itself", status=403)
    voice = request.match_info["voice"]
    engine: Engine = request.app[ENGINE_KEY]
    info = _designed_info(engine, voice) if voice in engine.voices() else None
    clip = (info or {}).get("compare")
    if clip is None:
        return _bad(f"voice {voice!r} has no comparison clip", status=404)
    try:
        with wave.open(str(clip.audio)) as source:
            pcm = source.readframes(MAX_COMPARE_S * SAMPLE_RATE)
    except (OSError, EOFError, wave.Error) as exc:
        return _bad(f"the comparison clip cannot be read ({type(exc).__name__})", status=500)
    return web.Response(body=pcm, content_type="application/octet-stream",
                        headers={"X-Sample-Rate": str(SAMPLE_RATE)})


async def get_tuning(request: web.Request) -> web.Response:
    engine: Engine = request.app[ENGINE_KEY]
    store = request.app[TUNING_KEY]
    saved = store.all()
    kokoro = _kokoro_voices(engine)
    blend_ok = bool(getattr(engine, "supports_blend", False))
    kokoro_knobs = [k for k in tuning.KNOB_ORDER if blend_ok or k != "blend"]
    rows = []
    for v in engine.voices():
        if v.startswith(DESIGNED_PREFIX):
            info = _designed_info(engine, v)
            row, entry = _designed_row(store, v, info)
            if clip := (info or {}).get("compare"):
                row["compare"] = {"label": clip.label, "text": clip.text}
            rows.append(row)
            if entry:
                saved[v] = entry
        else:
            rows.append({"voice": v, "engine": "kokoro", "tunable": True, "knobs": kokoro_knobs})
    return web.json_response({
        "ok": True,
        "version": tuning.FILE_VERSION,
        "sample_rate": SAMPLE_RATE,
        "file": str(store.path),
        "file_error": store.error,
        "saved": saved,
        "defaults": tuning.defaults(),
        "ranges": tuning.ranges(),
        "notes": tuning.NOTES,
        "voices": rows,
        "blend": {
            "available": blend_ok,
            "max_voices": tuning.MAX_BLEND,
            "voices": kokoro,
            "reason": None if blend_ok else "this Kokoro install cannot blend voices",
        },
    })


async def put_tuning(request: web.Request) -> web.Response:
    # A browser always sends Origin on a cross-site PUT; the native app and
    # local scripts send none. Refusing any Origin keeps websites out.
    if "Origin" in request.headers:
        return _bad("settings can only be saved from Mortimer itself", status=403)
    engine: Engine = request.app[ENGINE_KEY]
    voice = request.match_info["voice"]
    known = engine.voices()
    if voice not in known:
        return _bad(f"unknown voice {voice!r}", voices=known)
    info = _designed_info(engine, voice) if voice.startswith(DESIGNED_PREFIX) else None
    if voice.startswith(DESIGNED_PREFIX) and info is None:
        return _bad(f"voice {voice!r} is not tunable ({tuning.DESIGNED_NOTE})")
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _bad("body is not valid JSON")
    try:
        if info is not None:
            # Only what differs from today's sound is written, so "every slider
            # back where it started" saves an empty entry: the original sound.
            entry = tuning.designed_settings(info["kind"], body, info["model_defaults"])
        else:
            entry = tuning.validate_entry(body, kokoro_voices=_kokoro_voices(engine),
                                          blend_available=bool(getattr(engine, "supports_blend", False)))
    except tuning.TuningError as exc:
        return _bad(str(exc))
    store = request.app[TUNING_KEY]
    try:
        store.put(voice, entry)
    except OSError as exc:
        log.warning("could not save tuning for %s: %s", voice, exc)
        return _bad(f"could not save settings: {exc}", status=500)
    log.info("tuning saved for %s", voice)
    return web.json_response({"ok": True, "voice": voice,
                              "saved": entry if info is not None else store.get(voice)})


def make_app(engine: Engine, tuning_store: Any = None) -> web.Application:
    app = web.Application()
    app[ENGINE_KEY] = engine
    app[TUNING_KEY] = tuning_store if tuning_store is not None else tuning.TuningStore(tuning.tuning_path())
    app.router.add_get("/tuning", get_tuning)
    app.router.add_get("/compare/{voice}", get_compare)
    app.router.add_put("/tuning/{voice}", put_tuning)
    app.router.add_post("/warm", warm)
    app.router.add_get("/health", health)
    app.router.add_get("/voices", voices)
    app.router.add_post("/synthesize", synthesize)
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
    engine: Any = KokoroEngine(model_path, voices_path)
    designed = discover_designed_voices(designed_dir())
    if designed:
        engine = CombinedEngine(engine, DesignedVoiceEngine(designed))
        log.info("%d designed voice(s) found: %s", len(designed), ", ".join(sorted(designed)))
    log.info("serving on %s:%d (%d voices)", HOST, port, len(engine.voices()))
    app = make_app(engine)
    if designed:
        async def _shutdown(_app: web.Application) -> None:
            engine.shutdown()

        # The bot warms its selected voice on session start / voice switch.
        # Discovery must not load every installed model into a Daniel session.
        app.on_cleanup.append(_shutdown)
    web.run_app(app, host=HOST, port=port, print=None, handler_cancellation=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
