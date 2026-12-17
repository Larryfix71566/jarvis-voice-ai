"""Run a small synthetic Mac development probe against the pinned local Whisper model.

In a separate Python environment with mlx-whisper==0.4.3 and the verified
model files already on disk, run from the repository root:

    python -m tests.evals.local_asr_dev /path/to/model

The CLI runs under a macOS network-deny sandbox and prints a JSON receipt.
Exit 0 means inference completed; examine each transcript match separately.
This clean synthetic subset does not measure live turn timing or held-out quality.
"""
import argparse
import errno
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
import wave

from tests.evals.asr_fixtures import DEVELOPMENT

MODEL = "mlx-community/whisper-large-v3-turbo"
REVISION = "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb"
FILES = {
    "config.json": "b34fc29e4e11e0a25e812775dd67f4dd16fc2c8eb43d28ae25ff7d660ecb6379",
    "weights.safetensors": "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6",
}
LOADER = "0.4.3"
SANDBOX = "(version 1)(allow default)(deny network*)"


def verified_model(path):
    directory = path.resolve(strict=True)
    for name, expected in FILES.items():
        with (directory / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"model digest mismatch: {name}")
    return directory


def require_denied_network():
    # A loopback connection also has to be denied. ECONNREFUSED would mean
    # the kernel allowed the attempt and simply found no listener.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            probe.connect(("127.0.0.1", 9))
    except OSError as exc:
        if exc.errno in (errno.EPERM, errno.EACCES):
            return
    raise RuntimeError("network denial was not observed; stopping before inference")


def tokens(text):
    return re.findall(r"[\w']+", text.casefold())


def word_errors(reference, hypothesis):
    """Minimum word insertions, deletions and substitutions (Levenshtein)."""
    previous = list(range(len(hypothesis) + 1))
    for index, word in enumerate(reference, 1):
        row = [index]
        for j, other in enumerate(hypothesis, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (word != other)))
        previous = row
    return previous[-1]


def development_audio(text, directory):
    wav = directory / "input.wav"
    # Emit PCM directly; no microphone, shell, or external TTS service.
    if text:
        subprocess.run(
            ["/usr/bin/say", "-v", "Samantha", "-o", str(wav), "--file-format=WAVE",
             "--data-format=LEI16@16000", text], check=True, stdout=sys.stderr,
        )
    else:
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            stream.writeframes(bytes(2 * 16000))
    with wave.open(str(wav), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000):
            raise ValueError("expected 16 kHz mono signed 16-bit development audio")
        pcm = stream.readframes(stream.getnframes())
    if not pcm or (text and not any(pcm)):
        raise ValueError("empty synthetic utterance")
    return pcm


def run_probe(model_path):
    require_denied_network()
    os.environ["HF_HUB_OFFLINE"] = "1"
    if importlib.metadata.version("mlx-whisper") != LOADER:
        raise ValueError(f"expected mlx-whisper=={LOADER}")
    directory = verified_model(model_path)
    import mlx_whisper
    import numpy as np

    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for number, case in enumerate(DEVELOPMENT, 1):
            if case.condition not in {"clean", "silence"}:
                continue
            pcm = development_audio(case.transcript, Path(tmp))
            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            started = time.perf_counter()
            result = mlx_whisper.transcribe(
                audio, path_or_hf_repo=str(directory), language="en",
                temperature=0.0, condition_on_previous_text=False, verbose=None,
            )
            text = result["text"]
            reference, hypothesis = tokens(case.transcript), tokens(text)
            rows.append({
                "case_id": f"dev-{number:03}", "condition": case.condition,
                "pcm_sha256": hashlib.sha256(pcm).hexdigest(),
                "audio_seconds": len(audio) / 16000,
                "decode_seconds": round(time.perf_counter() - started, 3),
                "expected": case.transcript, "recognized": text.strip(),
                "reference_words": len(reference), "word_errors": word_errors(reference, hypothesis),
                "normalized_exact_match": reference == hypothesis,
            })
    total_words = sum(row["reference_words"] for row in rows)
    total_errors = sum(row["word_errors"] for row in rows)
    return {
        "word_error_rate": total_errors / total_words,
        "scope": "synthetic development transcription only", "model": MODEL,
        "revision": REVISION, "model_files_sha256": FILES, "mlx_whisper": LOADER,
        "macos": platform.mac_ver()[0], "architecture": platform.machine(),
        "network_profile": SANDBOX, "network_denial_observed": True,
        "renderer": "macOS say / Samantha", "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        parser.error("requires an Apple Silicon Mac")
    if args.worker:
        print(json.dumps(run_probe(args.model), indent=2))
        return 0
    return subprocess.run([
        "/usr/bin/sandbox-exec", "-p", SANDBOX, sys.executable, "-B", "-m",
        "tests.evals.local_asr_dev", "--worker", str(args.model.resolve()),
    ]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
