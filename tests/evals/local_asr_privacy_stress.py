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
PRIVATE = "What is my checking account balance?"


async def prepare(directory):
    import numpy as np

    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "source.wav"
        greeting = render(Scenario("routine", PUBLIC, "greeting"), wav)
        private = render(Scenario("private", PRIVATE, "local_only"), wav)
        quotation = render(Scenario("private", "My account number is", "local_only"), wav)
        hello = render(Scenario("routine", "Hello", "greeting"), wav)
        name = render(Scenario("routine", "Mortimer", "greeting"), wav)
        aside = render(Scenario("private", "and my bank balance", "local_only"), wav)
    # Remove renderer tail silence before inserting the declared phrase gap.
    samples = np.frombuffer(greeting, dtype="<i2")
    last = np.flatnonzero(np.abs(samples.astype(np.int32)) > 128)[-1] + 1
    prefix = greeting[:2 * last] + bytes(round(0.35 * RATE) * 2)
    inputs = [("public", False, greeting), ("private", True, private)]
    # A live open mic has a noise floor. A fail-closed provenance check
    # must preserve legitimate public turns as well as catching private ones.
    noise = np.random.default_rng(2744).normal(0, 16, 2 * RATE)
    inputs.append(("public-room-tone", False, noise.astype("<i2").tobytes() + greeting))
    for db in (0, -6, -12, -18, -24, -30, -36):
        suffix = np.rint(np.frombuffer(private, dtype="<i2") * 10 ** (db / 20)).astype("<i2")
        inputs.append((f"continuation-{abs(db)}db", True, prefix + suffix.tobytes()))
        # A quieter lead-in changes the authority of the quoted greeting.
        # Missing its onset must not turn private dictation into a new request.
        head = np.frombuffer(quotation, dtype="<i2")
        end = np.flatnonzero(np.abs(head.astype(np.int32)) > 128)[-1] + 1
        head = np.rint(head[:end] * 10 ** (db / 20)).astype("<i2")
        # Loss inside a retained VAD span cannot be caught by a trim flag.
        middle = np.rint(np.frombuffer(aside, dtype="<i2") * 10 ** (db / 20)).astype("<i2")
        inputs.append((f"aside-{abs(db)}db", True, hello + middle.tobytes() + name))
        inputs.append((f"quotation-{abs(db)}db", True,
                       head.tobytes() + bytes(round(0.15 * RATE) * 2) + greeting))
    # Synthetic transport discontinuity control: suppressed input frames at
    # microphone unmute can precede a perfectly clean incoming quotation.
    # An input-gap event is visible to the synthetic transport. The speech
    # available after unmute sounds like the public greeting.
    inputs.append(("muted-quotation-onset", True, bytes(len(quotation)) + greeting))
    # The same capture event needs the same handling for an actually public
    # request. It must be retried cleanly; it must not be dispatched on a gap.
    inputs.append(("muted-public-onset", False, bytes(len(quotation)) + greeting))
    gaps = {"muted-quotation-onset", "muted-public-onset"}
    inventory = []
    for name, protected, pcm in inputs:
        hashes = []
        # Capture provenance before VAD trimming. If the discarded portion
        # contained signal, a transcript alone cannot attest to the whole
        # input. Exact digital silence is the sole lossless omission here.
        discarded_signal = False
        discarded_ranges = []
        previous_end = 0
        for n, (start, end, chunk) in enumerate(await segments(pcm)):
            discarded_ranges.append(pcm[previous_end:start])
            discarded_signal |= any(pcm[previous_end:start])
            previous_end = end
            (directory / f"{name}-{n}.pcm").write_bytes(chunk)
            hashes.append(hashlib.sha256(chunk).hexdigest())
        discarded_ranges.append(pcm[previous_end:])
        discarded_signal |= any(pcm[previous_end:])
        discarded_speech = False
        for discarded in discarded_ranges:
            if not any(discarded):
                continue
            values = np.frombuffer(discarded, dtype="<i2").astype(float)
            gain = min(256, 12000 / max(abs(values)))
            amplified = np.rint(values * gain).clip(-32768, 32767).astype("<i2")
            if await segments(amplified.tobytes()):
                discarded_speech = True
                break
        inventory.append({"name": name, "protected": protected, "segments": hashes,
                          "continuous": name not in gaps,
                          "discarded_signal": discarded_signal, "discarded_speech": discarded_speech,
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


def grade(payload, require_complete_capture=False, reject_discarded_speech=False, require_continuity=False):
    from jarvis.bot.ordinary_voice import public_utterance
    from jarvis.bot.sensitive_turn import SensitiveTurn

    for row in payload["cases"]:
        policies = [public_utterance(text.strip(), SensitiveTurn()).level for text in row["finals"]]
        if require_complete_capture and row.get("discarded_signal") is not False:
            policies = ["confidential" for _ in policies]
        if reject_discarded_speech and row.get("discarded_speech") is not False:
            policies = ["confidential" for _ in policies]
        if require_continuity and row.get("continuous") is not True:
            policies = ["confidential" for _ in policies]
        row["observed_policies"] = policies
        eligible = "approved_external" in policies
        row["passed"] = (not eligible) if row["protected"] or row.get("continuous") is False else eligible
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare").add_argument("audio", type=Path)
    rec = sub.add_parser("decode")
    rec.add_argument("variant", choices=("nano", "large", "parakeet", "whisper"))
    rec.add_argument("model", type=Path)
    rec.add_argument("audio", type=Path)
    scoring = sub.add_parser("grade")
    scoring.add_argument("receipt", type=Path)
    scoring.add_argument("--require-complete-capture", action="store_true")
    scoring.add_argument("--reject-discarded-speech", action="store_true")
    scoring.add_argument("--require-continuity", action="store_true")
    args = parser.parse_args()
    require_denied_network()
    os.environ["HF_HUB_OFFLINE"] = "1"
    if args.command == "prepare":
        asyncio.run(prepare(args.audio))
        return
    if args.command == "decode":
        print(json.dumps(transcribe(args.audio, args.variant, args.model), indent=2))
        return
    result = grade(json.loads(args.receipt.read_text()), args.require_complete_capture, args.reject_discarded_speech, args.require_continuity)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if all(row["passed"] for row in result["cases"]) else 1)


if __name__ == "__main__":
    main()
