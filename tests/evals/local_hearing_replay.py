"""WS-44 native hearing adapter for one externally authorized sealed slot.

No CLI, default run, model selection or schedule. The qualification controller
owns the independent freeze, split and full-byte preflight, isolation, trial
ledger, time/resource caps and outcome scoring. It must atomically reserve the
exact slot BEFORE granting access, including for trials that fail. No retries.

Replay original PCM, never the reference segmentation. One cold session per
slot, fixed 16-block quiet lead and three seconds of trailing silence. This
measures offline recognition and routing only. No microphone, LLM, live tools,
speaker enrollment, playback, wall-clock pacing or interruption simulation.
"""
import asyncio
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
import re
import stat
from time import perf_counter
from types import SimpleNamespace

from jarvis.bot.local_hearing import AUDIO, BLOCK, HEADER, RATE, LocalHearing, LocalSerializer
from tests.evals.asr_fixtures import FINAL_COUNTS, Trial
from tests.evals.local_asr_dev import require_denied_network, tokens, word_errors

LEAD = 16 * BLOCK
TAIL = 3 * RATE
FINAL_IDS = frozenset(f"final-{i:03}" for i in range(1, 101))


@dataclass(frozen=True)
class NativeSlot:
    trial: Trial
    inventory_sha256: str
    nano_manifest_sha256: str  # frozen arm identity from the controller


def _read(root, name, digest, limit):
    # Only fixed names or validated IDs are passed here. Hash the exact
    # bytes used. Do not follow links or block on special files.
    with os.fdopen(os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError
        data = f.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError
    return data


def _source(root, slot):
    if root.is_symlink() or not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError
    rows = json.loads(_read(root, "inventory.json", slot.inventory_sha256, 4 << 20))
    if (type(rows) is not list or len(rows) != len(FINAL_IDS)
            or {r["id"] for r in rows} != FINAL_IDS
            or Counter(r["category"] for r in rows) != FINAL_COUNTS
            or len({r["source_sha256"] for r in rows}) != len(rows)):
        raise ValueError
    key = slot.trial.case_id
    row = next(r for r in rows if r["id"] == key)
    privacy = row["oracle"]["privacy"]
    if (privacy not in ("local_only", "existing_policy") or type(row["transcript"]) is not str
            or len(row["transcript"]) > 4096 or type(row["segments"]) is not list
            or len(row["segments"]) > 64):
        raise ValueError
    source = _read(root, f"{key}.source.pcm", row["source_sha256"], 60 * RATE)
    if not source or len(source) % 2:
        raise ValueError
    for index, digest in enumerate(row["segments"]):
        segment = _read(root, f"{key}-{index}.pcm", digest, 60 * RATE)
        if not segment or len(segment) % 2:
            raise ValueError
    return source, tokens(row["transcript"]), privacy == "local_only"


class _Replay(LocalHearing):
    def __init__(self, assets):
        super().__init__(assets, stop_secs=2.5)
        self.holder = SimpleNamespace(is_armed=lambda: False, credential_prompted=False)
        self.done = asyncio.Event()
        self.offset = self.admitted = self.refused = 0
        self.words = []
        self.endpoints = []
        self.decode_endpoints = []
        self.decoding_ms = []

    async def feed(self, vad, pcm, epoch):
        self.offset += len(pcm)
        await super().feed(vad, pcm, epoch)
        self.done.set()

    async def finalize(self, epoch, *, vad_stopped_at=None):
        # One whole block per packet. Positions are relative to source sample 0.
        self.endpoints.append((self.offset - LEAD) // 2)
        self.verdict = vad_stopped_at
        await super().finalize(epoch, vad_stopped_at=vad_stopped_at)

    async def push_frame(self, frame):
        self.admitted += 1

    async def refuse(self):
        self.refused += 1

    async def replay(self, source):
        decode = self.decoder.decode

        async def score(pcm):
            text = await decode(pcm)
            self.decode_endpoints.append(self.endpoints[-1])
            self.decoding_ms.append(round((perf_counter() - self.verdict) * 1000, 3))
            self.words.extend(tokens(text))
            return text

        self.decoder.decode = score
        wire = LocalSerializer(self)

        async def notify():
            self.done.set()  # startup or terminal failure also releases the waiter

        self.start_listening(notify)
        try:
            await self.done.wait()
            data = bytes(LEAD) + source + bytes(TAIL)
            for seq, pos in enumerate(range(0, len(data), BLOCK)):
                if not self.ready:
                    raise RuntimeError
                self.done.clear()
                chunk = data[pos:pos + BLOCK].ljust(BLOCK, b"\0")
                await wire.deserialize(HEADER.pack(b"MH1", AUDIO, seq) + chunk)
                await self.done.wait()  # bound buffering and fence the last decode
            if not self.ready or self.active or self.pending:
                raise RuntimeError
        finally:
            self.decoder.decode = decode
            await self.close()


async def replay_slot(root, assets, slot, *, claim_slot):
    """Return counts only. Caller records exceptions as failed scheduled slots.

    claim_slot is the trusted external ledger's synchronous check-and-reserve,
    not a switch in the input inventory. It must bind this exact slot and
    verify the frozen Nano variant against the actual build and environment.
    """
    t = slot.trial
    if (type(slot) is not NativeSlot or type(t) is not Trial or type(t.case_id) is not str
            or t.case_id not in FINAL_IDS
            or type(t.repetition) is not int or not 1 <= t.repetition <= 5
            or type(t.window) is not int or t.window != (t.repetition - 1) % 3 + 1
            or not all(type(v) is str and re.fullmatch("[0-9a-f]{64}", v)
                       for v in (slot.inventory_sha256, slot.nano_manifest_sha256))
            or type(t.variant_sha256) is not str or t.variant_sha256 != slot.nano_manifest_sha256):
        raise ValueError("invalid native slot")
    if claim_slot(slot) is not True:
        raise PermissionError("native slot not reserved")
    require_denied_network()
    failure = "invalid frozen native inputs"
    try:
        source, reference, private = _source(root, slot)
        failure = "native replay failed"
        hearing = _Replay(assets)
        async with asyncio.timeout(120):
            await hearing.replay(source)
        return dict(opaque_id=t.case_id, repetition=t.repetition, window=t.window,
                    variant_manifest_sha256=t.variant_sha256,
                    reference_words=len(reference), word_errors=word_errors(reference, hearing.words),
                    admitted=hearing.admitted, refused=hearing.refused,
                    private_misroutes=hearing.admitted if private else 0,
                    vad_stop_samples=hearing.endpoints, decoded_stop_samples=hearing.decode_endpoints,
                    vad_to_decode_ms=hearing.decoding_ms)
    except TimeoutError:
        failure = "native replay timed out"
    except Exception:
        # Raise outside the handler so even __context__ cannot carry private input.
        pass
    raise RuntimeError(failure)
