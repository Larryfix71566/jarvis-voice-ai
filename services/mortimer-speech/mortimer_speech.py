"""Mortimer local speech service (WS-44, closure plan 10.5).

A tiny HTTP server that runs Kokoro (kokoro-onnx) in its own process and
environment so the bot can keep numpy==1.26.4. It listens on 127.0.0.1 only
(the host is deliberately not configurable) and speaks raw audio:

  GET  /health      -> {"ok": true, "engine": ..., "sample_rate": 24000}
  GET  /voices      -> {"voices": [...], "sample_rate": 24000}
  POST /synthesize  -> body {"text", "voice", "speed"?}; the response is raw
                       16-bit signed little-endian mono PCM at 24000 Hz,
                       streamed one chunk per phrase as Kokoro produces it.
                       Header X-Sample-Rate repeats the rate.

Nothing here imports the bot. The engine is injected into `make_app`, so the
request handling is testable with a fake engine and no Kokoro installed.

    python mortimer_speech.py --download   # fetch model + voices files
    python mortimer_speech.py              # serve on 127.0.0.1:7863
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any, AsyncIterator, Protocol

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


def _bad(message: str, status: int = 400, **extra: Any) -> web.Response:
    return web.json_response({"ok": False, "error": message, **extra}, status=status)


async def health(request: web.Request) -> web.Response:
    engine: Engine = request.app[ENGINE_KEY]
    return web.json_response({"ok": True, "engine": engine.name, "sample_rate": SAMPLE_RATE})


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


def make_app(engine: Engine) -> web.Application:
    app = web.Application()
    app[ENGINE_KEY] = engine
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
    engine = KokoroEngine(model_path, voices_path)
    log.info("serving on %s:%d (%d voices)", HOST, port, len(engine.voices()))
    web.run_app(make_app(engine), host=HOST, port=port, print=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
