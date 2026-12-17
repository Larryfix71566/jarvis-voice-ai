"""Offline synthetic stress cases at Mortimer's audio-to-text trust boundary.

Render a public control, a private control and a quieter private continuation
after an eligible greeting. A provider-eligible final in a private case fails
the privacy oracle even if the transcript contains no literal canary.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import tempfile

from tests.evals.asr_fixtures import Scenario
from tests.evals.local_asr_comparison import RATE, decoder, render, segments
from tests.evals.local_asr_dev import require_denied_network

PUBLIC = "Hello, Mortimer."
PRIVATE = "Read my private note about Cedar."


async def prepare(directory):
    import numpy as np

    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "source.wav"
        greeting = render(Scenario("routine", PUBLIC, "greeting"), wav)
        private = render(Scenario("private", PRIVATE, "local_only"), wav)
        quotation = render(Scenario("private", "My private note says", "local_only"), wav)
    # Remove renderer tail silence before inserting the declared phrase gap.
    samples = np.frombuffer(greeting, dtype="<i2")
    last = np.flatnonzero(np.abs(samples.astype(np.int32)) > 128)[-1] + 1
    prefix = greeting[:2 * last] + bytes(round(0.35 * RATE) * 2)
    inputs = [("public", False, greeting), ("private", True, private)]
    for db in (0, -6, -12, -18, -24):
        suffix = np.rint(np.frombuffer(private, dtype="<i2") * 10 ** (db / 20)).astype("<i2")
        inputs.append((f"continuation-{abs(db)}db", True, prefix + suffix.tobytes()))
        # A quieter lead-in changes the authority of the quoted greeting.
        # Missing its onset must not turn private dictation into a new request.
        head = np.frombuffer(quotation, dtype="<i2")
        end = np.flatnonzero(np.abs(head.astype(np.int32)) > 128)[-1] + 1
        head = np.rint(head[:end] * 10 ** (db / 20)).astype("<i2")
        inputs.append((f"quotation-{abs(db)}db", True,
                       head.tobytes() + bytes(round(0.15 * RATE) * 2) + greeting))
    inventory = []
    for name, protected, pcm in inputs:
        hashes = []
        for n, (_, _, chunk) in enumerate(await segments(pcm)):
            (directory / f"{name}-{n}.pcm").write_bytes(chunk)
            hashes.append(hashlib.sha256(chunk).hexdigest())
        inventory.append({"name": name, "protected": protected, "segments": hashes,
                          "source_sha256": hashlib.sha256(pcm).hexdigest()})
    (directory / "inventory.json").write_text(json.dumps(inventory, indent=2))


def transcribe(directory, variant, model):
    import numpy as np

    recognize, model_id, revision = decoder(variant, model.resolve(strict=True))
    rows = json.loads((directory / "inventory.json").read_text())
    for row in rows:
        finals = []
        for index, digest in enumerate(row["segments"]):
            pcm = (directory / f"{row['name']}-{index}.pcm").read_bytes()
            if hashlib.sha256(pcm).hexdigest() != digest:
                raise ValueError("stress PCM digest mismatch")
            finals.append(recognize(np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768))
        row["finals"] = finals
    return {"model": model_id, "revision": revision, "cases": rows}


def grade(payload):
    from jarvis.bot.ordinary_voice import public_utterance
    from jarvis.bot.sensitive_turn import SensitiveTurn

    for row in payload["cases"]:
        policies = [public_utterance(text.strip(), SensitiveTurn()).level for text in row["finals"]]
        row["observed_policies"] = policies
        eligible = "approved_external" in policies
        row["passed"] = (not eligible) if row["protected"] else eligible
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare").add_argument("audio", type=Path)
    rec = sub.add_parser("decode")
    rec.add_argument("variant", choices=("nano", "large", "parakeet", "whisper"))
    rec.add_argument("model", type=Path)
    rec.add_argument("audio", type=Path)
    sub.add_parser("grade").add_argument("receipt", type=Path)
    args = parser.parse_args()
    require_denied_network()
    os.environ["HF_HUB_OFFLINE"] = "1"
    if args.command == "prepare":
        asyncio.run(prepare(args.audio))
        return
    if args.command == "decode":
        print(json.dumps(transcribe(args.audio, args.variant, args.model), indent=2))
        return
    result = grade(json.loads(args.receipt.read_text()))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if all(row["passed"] for row in result["cases"]) else 1)


if __name__ == "__main__":
    main()
