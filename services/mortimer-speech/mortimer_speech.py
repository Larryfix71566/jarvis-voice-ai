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
import sys
import threading
import urllib.request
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


class KokoroEngine:
    name = "kokoro-onnx"

    def __init__(self, model_path: Path, voices_path: Path):
        import numpy as np  # numpy 2 lives in this service's venv only
        from kokoro_onnx import Kokoro

        self._np = np
        self._kokoro = Kokoro(str(model_path), str(voices_path))

    def voices(self) -> list[str]:
        return sorted(self._kokoro.get_voices())

    async def stream(self, text: str, voice: str, speed: float) -> AsyncIterator[bytes]:
        np = self._np
        async for samples, rate in self._kokoro.create_stream(
            text, voice=voice, speed=speed, lang=lang_for_voice(voice)
        ):
            if rate != SAMPLE_RATE:  # never expected; fail loudly, not silently
                raise RuntimeError(f"kokoro returned {rate} Hz, expected {SAMPLE_RATE}")
            yield (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16).tobytes()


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


class VoiceNotReady(Exception):
    def __init__(self, state: str):
        super().__init__(f"voice not ready ({state})")
        self.state = state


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


class DesignedVoiceEngine:
    """Qwen3-TTS Base voice cloning. All MLX work runs on one thread."""

    name = "qwen3-tts"

    def __init__(self, voices: dict[str, DesignedVoice], *, load_model=None,
                 load_reference=None, load_isolation=None):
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

    async def stream(self, text: str, voice: str, speed: float) -> AsyncIterator[bytes]:
        state = self._states[voice]
        if state != "ready":
            raise VoiceNotReady(self.warm(voice))
        if speed != 1.0 and not self._speed_logged:
            self._speed_logged = True
            log.debug("designed voices ignore speed (got %s)", speed)
        spec = self._voices[voice]
        model = self._models[spec.model]
        ref = self._refs[voice]
        effects = self._effects.get(voice)
        if self._turn is not None and not self._turn.done():
            raise VoiceNotReady("busy")
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        stop = self._stop = threading.Event()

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

        def produce() -> None:
            from contextlib import nullcontext

            gen = None
            try:
                import numpy as np  # lazy: only the real engine path needs it

                has_source_audio = False
                with (effects.stream(stop) if effects is not None else nullcontext()) as effect:
                    gen = model.generate(
                        text=text, ref_audio=ref, ref_text=spec.ref_text,
                        lang_code=spec.lang_code, stream=True,
                        streaming_interval=STREAMING_INTERVAL_S,
                    )
                    results = iter(gen)
                    while not stop.is_set():
                        try:
                            result = next(results)
                        except StopIteration:
                            break
                        if stop.is_set():
                            break
                        rate = int(result.sample_rate)
                        if rate != SAMPLE_RATE:
                            raise RuntimeError(f"qwen3-tts returned {rate} Hz, expected {SAMPLE_RATE}")
                        audio = np.array(result.audio, dtype=np.float32).reshape(-1)
                        if effect is None:
                            # A zero-length result must not become a chunk: the
                            # HTTP layer sends 200 on the first chunk whatever
                            # its length, and a 200 with no audio is silence the
                            # bot cannot tell from success. With no chunk at
                            # all it answers 500 and the bot falls back.
                            if len(audio):
                                put("chunk", (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
                        elif len(audio):
                            has_source_audio = True
                            for pcm in effect.feed(audio):
                                put("chunk", pcm)
                    if effect is not None and not stop.is_set():
                        # An effects tail alone must not turn an empty model
                        # result into successful audio and suppress fallback.
                        if not has_source_audio:
                            raise RuntimeError("designed voice produced no audio")
                        for pcm in effect.finish():
                            put("chunk", pcm)
            except Exception as exc:  # noqa: BLE001 - surfaced to the consumer
                if effects is not None and not stop.is_set():
                    log.warning("Full Isolation synthesis failed (%s)", type(exc).__name__)
                put("error", exc if effects is None else VoiceNotReady("local synthesis failed"))
            finally:
                close = getattr(gen, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:  # noqa: BLE001
                        pass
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

    def __init__(self, kokoro: Engine, designed: DesignedVoiceEngine):
        self._kokoro = kokoro
        self._designed = designed
        self.name = f"{kokoro.name}+qwen3-tts"

    def voices(self) -> list[str]:
        return list(self._kokoro.voices()) + sorted(self._designed.voices())

    def stream(self, text: str, voice: str, speed: float) -> AsyncIterator[bytes]:
        if voice.startswith(DESIGNED_PREFIX):
            return self._designed.stream(text, voice, speed)
        return self._kokoro.stream(text, voice, speed)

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


def _parse(body: Any, known: list[str]) -> tuple[str, str, float] | web.Response:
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
    speed = body.get("speed", 1.0)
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

    resp = web.StreamResponse(
        headers={"Content-Type": "application/octet-stream",
                 "X-Sample-Rate": str(SAMPLE_RATE)})
    gen = engine.stream(text, voice, speed)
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


def make_app(engine: Engine) -> web.Application:
    app = web.Application()
    app[ENGINE_KEY] = engine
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
