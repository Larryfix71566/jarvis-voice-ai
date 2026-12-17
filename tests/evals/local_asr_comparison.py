"""Compare local recognizers on shared synthetic development audio on the Mac.

Run each command in its pinned environment under sandbox-exec with network
denied. prepare uses the bot's Pipecat stack. decode uses the isolated model
environment. Each decode prints a JSON receipt to stdout.
"""
import argparse
import asyncio
from collections import deque
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import wave

from tests.evals.asr_fixtures import DEVELOPMENT
from tests.evals.local_asr_dev import (
    FILES, LOADER, MODEL, REVISION, require_denied_network, tokens, word_errors,
)

RATE = 16000
MODEL_DIR = Path(__file__).with_name("asr_model_pins")


def render(case, wav):
    import numpy as np

    if case.condition == "silence":
        return bytes(RATE * 2)
    voice = {"accent_a": "Karen", "accent_b": "Moira"}.get(case.condition, "Samantha")
    phrase = case.transcript
    if case.condition == "pause":
        phrase = phrase.replace(",", " [[slnc 850]]")
    subprocess.run(["/usr/bin/say", "-v", voice, "-o", str(wav),
                    "--file-format=WAVE", "--data-format=LEI16@16000", phrase], check=True, timeout=20)
    with wave.open(str(wav), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, RATE):
            raise ValueError("unexpected synthetic audio format")
        pcm = stream.readframes(stream.getnframes())
    if not any(pcm):
        raise ValueError("system speech renderer returned silence")
    if case.condition in ("fan", "street"):
        samples = np.frombuffer(pcm, dtype="<i2").astype(float)
        rng = np.random.default_rng(2744)
        noise = rng.normal(size=samples.size)
        if case.condition == "fan":
            noise = np.convolve(noise, np.ones(16) / 16, mode="same")
        noise *= np.sqrt(np.mean(samples**2) / np.mean(noise**2)) * 0.25
        pcm = np.clip(samples + noise, -32768, 32767).astype("<i2").tobytes()
    return pcm


async def segments(pcm, *, stop_secs=2.5):
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.audio.vad.vad_analyzer import VADParams, VADState

    analyzer = SileroVADAnalyzer(params=VADParams(stop_secs=stop_secs))
    analyzer.set_sample_rate(RATE)
    width = analyzer.num_frames_required() * 2
    # Keep the onset the analyzer needed to confirm a start. Flush real
    # end-of-turn events by feeding silence, never by submitting a partial.
    preroll = deque(maxlen=16)
    active = None
    source = pcm + bytes(3 * RATE * 2)
    completed = []
    try:
        for offset in range(0, len(source), width):
            frame = source[offset:offset + width].ljust(width, b"\0")
            state = await analyzer.analyze_audio(frame)
            if active is None:
                preroll.append(frame)
                if state == VADState.SPEAKING:
                    start_offset = offset + width - len(preroll) * width
                    active = bytearray(b"".join(preroll))
                    preroll.clear()
            else:
                active.extend(frame)
                if state == VADState.QUIET:
                    completed.append((start_offset, offset + width, bytes(active)))
                    active = None
    finally:
        await analyzer.cleanup()
    return completed


async def prepare(directory, stop_secs=2.5):
    directory.mkdir(parents=True, exist_ok=False)
    inventory = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, case in enumerate(DEVELOPMENT, 1):
            case_id = f"dev-{index:03}"
            pcm = render(case, Path(tmp) / "sample.wav")
            chunks = await segments(pcm, stop_secs=stop_secs)
            digests = []
            timings = []
            for number, (start, end, chunk) in enumerate(chunks):
                timings.append({"start_sample": start // 2, "final_sample": end // 2})
                (directory / f"{case_id}-{number}.pcm").write_bytes(chunk)
                digests.append(hashlib.sha256(chunk).hexdigest())
            inventory.append({"id": case_id, "condition": case.condition,
                              "source_sha256": hashlib.sha256(pcm).hexdigest(),
                              "stop_seconds": stop_secs, "source_samples": len(pcm) // 2, "boundaries": timings, "segments": digests})
    (directory / "inventory.json").write_text(json.dumps(inventory, indent=2))


def verified_files(directory, pins):
    for name, digest in pins.items():
        with (directory / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"model digest mismatch: {name}")


def decoder(variant, directory):
    if variant == "whisper":
        import mlx_whisper

        if importlib.metadata.version("mlx-whisper") != LOADER:
            raise ValueError("unexpected Whisper loader")
        verified_files(directory, FILES)
        def recognize(audio):
            return mlx_whisper.transcribe(audio, path_or_hf_repo=str(directory),
                        language="en", temperature=0.0, condition_on_previous_text=False,
                        verbose=None)["text"]
        return recognize, MODEL, REVISION
    import mlx.core as mx
    from mlx_audio.stt import load

    if importlib.metadata.version("mlx-audio") != "0.6.12":
        raise ValueError("unexpected MLX Audio loader")
    manifest = json.loads((MODEL_DIR / f"{variant}.json").read_text())
    verified_files(directory, manifest["files"])
    model = load(str(directory))
    def recognize(audio):
        if variant == "parakeet":
            return model.generate(mx.array(audio)).text
        return model.generate(audio, language="en", transcript_mode="verbatim",
                              sample_rate=RATE, max_tokens=128).text
    return recognize, manifest["model"], manifest["revision"]


def decode(variant, directory, audio_dir, partials=False):
    import numpy as np

    run, model, revision = decoder(variant, directory.resolve(strict=True))
    inventory_bytes = (audio_dir / "inventory.json").read_bytes()
    inventory = json.loads(inventory_bytes)
    rows = []
    for index, (item, case) in enumerate(zip(inventory, DEVELOPMENT, strict=True), 1):
        case_id = f"dev-{index:03}"
        if item["id"] != case_id or item["condition"] != case.condition:
            raise ValueError("development inventory mismatch")
        results = []
        elapsed = []
        previews = []
        for number, digest in enumerate(item["segments"]):
            pcm = (audio_dir / f"{case_id}-{number}.pcm").read_bytes()
            if hashlib.sha256(pcm).hexdigest() != digest:
                raise ValueError("paired segment digest mismatch")
            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            if partials and case.condition == "barge_in":
                # Predeclared 0.5 s then 0.25 s cadence on the same timeline.
                # These are observations only. A word count cannot establish
                # speaker identity, stop actual playback or dispatch a request.
                boundary = item["boundaries"][number]
                available = 0.0
                for tick in (0.5, 0.75, 1.0, 1.25, 1.5):
                    sample = round(tick * RATE) - boundary["start_sample"]
                    if sample <= 0 or sample >= len(audio) or tick < available:
                        continue
                    before = time.perf_counter()
                    partial = run(audio[:sample]).strip()
                    available = tick + time.perf_counter() - before
                    previews.append({"at_seconds": tick, "ready_seconds": round(available, 4),
                                     "recognized": partial})
            start = time.perf_counter()
            results.append(run(audio).strip())
            elapsed.append(round(time.perf_counter() - start, 4))
        output = " ".join(results)
        ref, hyp = tokens(case.transcript), tokens(output)
        rows.append({**item, "expected": case.transcript, "recognized": output,
                     "words": len(ref), "errors": word_errors(ref, hyp), "exact": hyp == ref,
                     "decode_seconds": elapsed, "previews": previews})
    return {"model": model, "revision": revision, "network_denial_observed": True,
            "inventory_sha256": hashlib.sha256(inventory_bytes).hexdigest(),
            "scope": "synthetic development, utterances only; no live tools or playback",
            "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("audio", type=Path)
    prep.add_argument("--stop-seconds", type=float, choices=(2.5, 0.8), default=2.5)
    dec = commands.add_parser("decode")
    dec.add_argument("variant", choices=("whisper", "nano", "large", "parakeet"))
    dec.add_argument("model", type=Path)
    dec.add_argument("audio", type=Path)
    dec.add_argument("--partials", action="store_true", help="measure bounded interruption previews")
    args = parser.parse_args()
    require_denied_network()
    os.environ["HF_HUB_OFFLINE"] = "1"
    if args.command == "prepare":
        asyncio.run(prepare(args.audio, args.stop_seconds))
    else:
        print(json.dumps(decode(args.variant, args.model, args.audio, args.partials), indent=2))


if __name__ == "__main__":
    main()
