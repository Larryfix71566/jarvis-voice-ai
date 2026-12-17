"""Score one frozen synthetic screening manifest without exposing its contents.

The scorer emits anonymized case IDs, error counts and slot preservation. It
does not execute tools or interpret transcription as evidence of task completion.
Run a single model at a time in its network-denied inference environment.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import time

from tests.evals.local_asr_comparison import decoder
from tests.evals.local_asr_dev import require_denied_network, tokens, word_errors

_SMALL = ("zero one two three four five six seven eight nine ten eleven twelve "
          "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBERS = {name: index for index, name in enumerate(_SMALL)}
_NUMBERS.update({name: 10 * index for index, name in enumerate(_TENS, 2)})


def canonical(text):
    words = tokens(text)
    result = []
    index = 0
    while index < len(words):
        word = words[index]
        if word in _NUMBERS:
            number = _NUMBERS[word]
            if word in _TENS and index + 1 < len(words) and words[index + 1] in _SMALL[1:10]:
                index += 1
                number += _NUMBERS[words[index]]
            word = str(number)
        result.append(word)
        index += 1
    return result


def includes(words, slot):
    target = canonical(slot)
    return bool(target) and any(words[i:i + len(target)] == target for i in range(len(words)))


def run(variant, model, directory, expected_hash, repetition):
    import numpy as np

    raw = (directory / "inventory.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError("frozen screening inventory hash mismatch")
    rows = json.loads(raw)
    if len(rows) != 60 or {row["id"] for row in rows} != {f"screen-{n:03}" for n in range(1, 61)}:
        raise ValueError("requires a separate, complete screening inventory")
    random.Random(2744 + repetition).shuffle(rows)
    recognize, identity, revision = decoder(variant, model.resolve(strict=True))
    results = []
    for row in rows:
        texts = []
        timings = []
        for i, expected in enumerate(row["segments"]):
            pcm = (directory / f"{row['id']}-{i}.pcm").read_bytes()
            if hashlib.sha256(pcm).hexdigest() != expected:
                raise ValueError("screening segment hash mismatch")
            start = time.perf_counter()
            texts.append(recognize(np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768))
            timings.append(round(time.perf_counter() - start, 4))
        text = " ".join(texts)
        ref, hyp = tokens(row["transcript"]), tokens(text)
        normalized = canonical(text)
        slots = row["oracle"]["slots"]
        results.append({"id": row["id"], "category": row["category"], "finals": len(texts),
                        "words": len(ref), "errors": word_errors(ref, hyp),
                        "equivalent_words": normalized == canonical(row["transcript"]),
                        "slots": len(slots), "matched_slots": sum(includes(normalized, s) for s in slots),
                        "decode_seconds": timings})
    return {"model": identity, "revision": revision, "screen_sha256": expected_hash,
            "repetition": repetition, "cases": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("nano", "large", "whisper", "parakeet"))
    parser.add_argument("model", type=Path)
    parser.add_argument("screen", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("repetition", type=int, choices=(1, 2, 3))
    args = parser.parse_args()
    require_denied_network()
    os.environ["HF_HUB_OFFLINE"] = "1"
    if not re.fullmatch(r"[a-f0-9]{64}", args.sha256):
        parser.error("invalid screening commitment")
    print(json.dumps(run(args.variant, args.model, args.screen, args.sha256, args.repetition)))
