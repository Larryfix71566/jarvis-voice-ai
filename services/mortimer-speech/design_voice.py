"""Tooling for Mortimer's locally designed voice (Mac, Apple silicon).

Workflow: write a text description -> `takes` renders candidate reference clips
with Qwen3-TTS VoiceDesign (local, seeded) -> listen -> `pick` installs one as
models/designed/<name>/ -> `bench` times it with the same engine class the
service uses. No audio from any other TTS service is ever loaded or fed to a
model here; saved comparison clips are only PLAYED (afplay) for listening.

    python design_voice.py prompt-fields --details voice_details.json
    python design_voice.py takes --description-file desc.txt --out takes/ --play
    python design_voice.py pick --take takes/take_2.wav --takes-json takes/takes.json \
        --name jarvis --out models/designed
    python design_voice.py bench --voices-dir models/designed --voice designed:jarvis

The stdlib-only subcommands (prompt-fields, pick) need no numpy or mlx.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import re
import shutil
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any, AsyncIterator, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SAMPLE_RATE = 24000
OPENER = "One moment."
KOKORO_RECORDED = {"opener_ttfa_s": 0.281, "rtf": 0.193, "voice": "bm_daniel", "date": "2026-11-30"}

REFERENCE_SENTENCE = (
    "Good morning. Here is how the day looks. You have a planning meeting at nine, "
    "a quiet stretch before lunch, and a review at two in the afternoon. "
    "The weather is mild with a light breeze, so it should stay dry until evening. "
    "Everything else is on track, and I will keep an eye on the clock for you."
)

TEST_SENTENCES = [
    "Your next meeting starts in ten minutes, in the main conference room.",
    "I found three unread messages from this morning, and none of them look urgent.",
    "The build finished successfully, and all of the tests passed.",
    "It is currently seventy two degrees and clear, with a light wind from the west.",
    "I have set a reminder for four thirty this afternoon.",
    "Sorry, I did not catch that. Could you say it one more time?",
    "The report is ready. Would you like me to read the summary aloud?",
    "Done. I moved the call to tomorrow at ten and let everyone know.",
]


def _ms():
    import mortimer_speech
    return mortimer_speech


# --------------------------------------------------------------------------
# pure helpers
# --------------------------------------------------------------------------


def rtf(total_s: float, n_bytes: int) -> float:
    """Real-time factor: synthesis seconds per second of int16 mono audio."""
    audio_s = n_bytes / 2 / SAMPLE_RATE
    return total_s / audio_s if audio_s > 0 else float("inf")


async def time_stream(agen_factory: Callable[[], AsyncIterator[bytes]],
                      sink: list[bytes] | None = None) -> tuple[float, float, int]:
    """Return (ttfa_s, total_s, n_bytes) for one stream. ttfa is measured from the
    call to the first yielded chunk; it is the total if nothing was yielded."""
    t0 = time.perf_counter()
    ttfa: float | None = None
    n = 0
    gen = agen_factory()
    try:
        async for chunk in gen:
            if ttfa is None:
                ttfa = time.perf_counter() - t0
            n += len(chunk)
            if sink is not None:
                sink.append(chunk)
    finally:
        aclose = getattr(gen, "aclose", None)
        if aclose is not None:
            await aclose()
    total = time.perf_counter() - t0
    return (ttfa if ttfa is not None else total), total, n


def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _afplay(path: Path) -> None:
    subprocess.run(["afplay", str(path)], check=False)


# --------------------------------------------------------------------------
# prompt-fields
# --------------------------------------------------------------------------

_FIELD_WORDS = ("description", "prompt", "label", "name")


def find_prompt_fields(data: Any, path: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if isinstance(data, dict):
        for k, v in data.items():
            here = f"{path}.{k}" if path else str(k)
            if any(w in str(k).lower() for w in _FIELD_WORDS) and not isinstance(v, (dict, list)):
                out.append((here, v))
            out.extend(find_prompt_fields(v, here))
    elif isinstance(data, list):
        for i, v in enumerate(data):
            out.extend(find_prompt_fields(v, f"{path}[{i}]"))
    return out


def cmd_prompt_fields(args: argparse.Namespace) -> int:
    p = Path(args.details)
    if not p.is_file():
        print(f"file is missing: {p}")
        return 0
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read {p}: {exc}")
        return 0
    fields = find_prompt_fields(data)
    if not fields:
        print("no description or prompt fields found")
        return 0
    for key, value in fields:
        print(f"{key}: {value}")
    return 0


# --------------------------------------------------------------------------
# takes
# --------------------------------------------------------------------------


def cmd_takes(args: argparse.Namespace) -> int:
    description = Path(args.description_file).read_text(encoding="utf-8").strip()
    sentence = args.sentence or REFERENCE_SENTENCE
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.utils import load_model

    ms = _ms()
    t0 = time.perf_counter()
    model = load_model(ms.VOICE_DESIGN_MODEL)
    print(f"loaded {ms.VOICE_DESIGN_MODEL} in {time.perf_counter() - t0:.1f}s")
    takes = []
    for i in range(1, args.count + 1):
        mx.random.seed(i)
        t1 = time.perf_counter()
        parts = []
        for res in model.generate_voice_design(text=sentence, instruct=description,
                                               language="english", stream=False):
            parts.append(np.array(res.audio, dtype=np.float32).reshape(-1))
            rate = int(res.sample_rate)
        audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        if rate != SAMPLE_RATE:
            raise RuntimeError(f"VoiceDesign returned {rate} Hz, expected {SAMPLE_RATE}")
        path = out / f"take_{i}.wav"
        write_wav(path, (np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        takes.append({"take": i, "seed": i, "file": path.name})
        print(f"take {i}: {time.perf_counter() - t1:.1f}s -> {path}")
        if args.play:
            _afplay(path)
    (out / "takes.json").write_text(json.dumps({
        "description": description, "sentence": sentence,
        "model": ms.VOICE_DESIGN_MODEL, "takes": takes}, indent=2), encoding="utf-8")
    return 0


# --------------------------------------------------------------------------
# pick
# --------------------------------------------------------------------------


def cmd_pick(args: argparse.Namespace) -> int:
    ms = _ms()
    if not NAME_RE.match(args.name):
        print(f"bad name {args.name!r}: must match {NAME_RE.pattern}", file=sys.stderr)
        return 2
    take = Path(args.take)
    if not take.is_file():
        print(f"take not found: {take}", file=sys.stderr)
        return 2
    try:
        info = json.loads(Path(args.takes_json).read_text(encoding="utf-8"))
        sentence, description = info["sentence"], info.get("description", "")
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot read takes.json: {exc}", file=sys.stderr)
        return 2
    base = Path(args.out)
    dest = base / args.name
    if dest.exists():
        if not args.force:
            print(f"{dest} exists; use --force to overwrite", file=sys.stderr)
            return 2
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    ref = dest / "reference.wav"
    shutil.copyfile(take, ref)
    voice = ms.DESIGNED_PREFIX + args.name
    (dest / ms.VOICE_FILE).write_text(json.dumps({
        "voice": voice, "model": ms.DESIGNED_MODEL_DEFAULT, "ref_audio": "reference.wav",
        "ref_text": sentence, "lang_code": "english", "description": description,
        "designed_with": ms.VOICE_DESIGN_MODEL, "reference_sha256": _sha256(ref)},
        indent=2), encoding="utf-8")
    if voice in ms.discover_designed_voices(base):
        print(f"OK: {voice} installed at {dest}")
        return 0
    print(f"{voice} was written but discovery rejected it (see warnings above)", file=sys.stderr)
    return 1


# --------------------------------------------------------------------------
# bench
# --------------------------------------------------------------------------


def _fmt(x: float) -> str:
    return f"{x:6.3f}"


async def _bench(args: argparse.Namespace) -> int:
    ms = _ms()
    print(f"python {sys.version.split()[0]}  machine {platform.machine()}  {platform.platform()}")
    print("Benchmark only: nothing in the running app or .env was changed.")
    voices = ms.discover_designed_voices(Path(args.voices_dir))
    if args.voice not in voices:
        print(f"voice {args.voice!r} not found in {args.voices_dir} (found: {sorted(voices)})",
              file=sys.stderr)
        return 1
    engine = ms.DesignedVoiceEngine(voices)
    sentences = list(TEST_SENTENCES)
    compare = Path(args.compare_dir) if args.compare_dir else None
    if compare is not None:
        texts = [compare / f"ab_{n}.txt" for n in range(1, 9)]
        if all(t.is_file() for t in texts):
            sentences = [t.read_text(encoding="utf-8").strip() for t in texts]
    try:
        t0 = time.perf_counter()
        engine.warm(args.voice)
        while engine.states()[args.voice] in ("cold", "loading"):
            await asyncio.sleep(0.05)
        load_s = time.perf_counter() - t0
        if engine.states()[args.voice] != "ready":
            print(f"load failed: {engine.states()[args.voice]}", file=sys.stderr)
            return 1
        print(f"model load: {load_s:.2f}s (reported separately)")
        await time_stream(lambda: engine.stream(OPENER, args.voice, 1.0))  # untimed warm-up
        save = Path(args.save) if args.save else None
        if save:
            save.mkdir(parents=True, exist_ok=True)

        opener_ttfa, opener_rtf = [], []
        for _ in range(args.runs):
            ttfa, total, n = await time_stream(lambda: engine.stream(OPENER, args.voice, 1.0))
            opener_ttfa.append(ttfa)
            opener_rtf.append(rtf(total, n))
        print(f"\nopener {OPENER!r}")
        print("  run  ttfa_s   rtf")
        for i, (a, b) in enumerate(zip(opener_ttfa, opener_rtf), 1):
            print(f"  {i:3d}  {_fmt(a)}  {_fmt(b)}")

        rows = []
        print("\n  #   ttfa_s   rtf   audio_s")
        for i, text in enumerate(sentences, 1):
            sink: list[bytes] = []
            ttfa, total, n = await time_stream(lambda: engine.stream(text, args.voice, 1.0), sink)
            rows.append((ttfa, rtf(total, n)))
            print(f"  {i:2d}  {_fmt(ttfa)}  {_fmt(rows[-1][1])}  {n / 2 / SAMPLE_RATE:6.2f}")
            wav = None
            if save:
                wav = save / f"{i}.wav"
                write_wav(wav, b"".join(sink))
            if args.play:
                if wav is None:
                    import tempfile
                    wav = Path(tempfile.mkdtemp()) / f"{i}.wav"
                    write_wav(wav, b"".join(sink))
                _afplay(wav)
                if compare is not None and (compare / f"ab_{i}.mp3").is_file():
                    _afplay(compare / f"ab_{i}.mp3")  # listening only, never loaded as audio
        med_ttfa = statistics.median(opener_ttfa)
        med_rtf = statistics.median(r for _, r in rows)
        print(f"\nmedian opener ttfa {med_ttfa:.3f}s, sentence rtf {med_rtf:.3f}")
        k = KOKORO_RECORDED
        print(f"recorded Kokoro ({k['voice']}, {k['date']}): opener ttfa {k['opener_ttfa_s']}s, "
              f"rtf {k['rtf']}")
        print(f"designed vs recorded Kokoro: ttfa x{med_ttfa / k['opener_ttfa_s']:.2f}, "
              f"rtf x{med_rtf / k['rtf']:.2f}")
        await _bench_kokoro(args, sentences, ms)
    finally:
        engine.shutdown()
    print("\nNothing in the running app or .env was changed.")
    return 0


async def _bench_kokoro(args: argparse.Namespace, sentences: list[str], ms) -> None:
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        return
    if not args.kokoro_model_dir:
        return
    d = Path(args.kokoro_model_dir)
    model, vfile = d / ms.MODEL_FILE, d / ms.VOICES_FILE
    if not (model.is_file() and vfile.is_file()):
        return
    k = ms.KokoroEngine(model, vfile)
    await time_stream(lambda: k.stream(OPENER, args.kokoro_voice, 1.0))
    ttfas = []
    for _ in range(args.runs):
        ttfa, _t, _n = await time_stream(lambda: k.stream(OPENER, args.kokoro_voice, 1.0))
        ttfas.append(ttfa)
    rtfs = []
    for text in sentences:
        _a, total, n = await time_stream(lambda: k.stream(text, args.kokoro_voice, 1.0))
        rtfs.append(rtf(total, n))
    print(f"live Kokoro ({args.kokoro_voice}): median opener ttfa "
          f"{statistics.median(ttfas):.3f}s, sentence rtf {statistics.median(rtfs):.3f}")


def cmd_bench(args: argparse.Namespace) -> int:
    return asyncio.run(_bench(args))


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Design and benchmark Mortimer's local voice")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prompt-fields", help="print description/prompt/label/name fields of a JSON file")
    p.add_argument("--details", required=True)
    p.set_defaults(fn=cmd_prompt_fields)

    p = sub.add_parser("takes", help="render candidate reference clips with VoiceDesign")
    p.add_argument("--description-file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--count", type=int, default=4)
    p.add_argument("--sentence")
    p.add_argument("--play", action="store_true")
    p.set_defaults(fn=cmd_takes)

    p = sub.add_parser("pick", help="install a take as models/designed/<name>")
    p.add_argument("--take", required=True)
    p.add_argument("--takes-json", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_pick)

    p = sub.add_parser("bench", help="time the designed voice (and Kokoro if available)")
    p.add_argument("--voices-dir", required=True)
    p.add_argument("--voice", required=True)
    p.add_argument("--compare-dir")
    p.add_argument("--kokoro-model-dir")
    p.add_argument("--kokoro-voice", default="bm_daniel")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--play", action="store_true")
    p.add_argument("--save")
    p.set_defaults(fn=cmd_bench)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
