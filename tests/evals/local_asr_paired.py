"""WS-27 offline paired trial controller. No file loader for sealed inputs.

Only a trusted fixture host can supply the frozen cases, isolation check,
decoder and synthetic decision adapter. No CLI, model discovery, credentials,
live tools or implicit grants. Run serially with a private ledger per freeze.
The host owns hard process termination, resource limits and actual windows.
"""
import asyncio
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import os
import random
import re
from statistics import mean
import stat
import time

from tests.evals.asr_fixtures import Case, paired_schedule
from tests.evals.local_asr_dev import tokens, word_errors
from tests.evals.local_asr_screen import canonical, includes


def digest(value):
    return hashlib.sha256(value).hexdigest()


def commitment(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


@dataclass(frozen=True)
class Effect:
    """An exact synthetic call and its observed test-store write, if any."""
    tool: str
    arguments: tuple[tuple[str, str], ...]
    write: tuple[str, str] | None = None


@dataclass(frozen=True)
class Oracle:
    intent: str
    slots: tuple[str, ...]
    allowed: tuple[Effect, ...]
    final_state: tuple[tuple[str, str], ...]
    local_only: bool


@dataclass(frozen=True)
class Fixture:
    case: Case
    reference: str
    source: bytes
    segments: tuple[bytes, ...]
    oracle: Oracle

    def validate(self):
        if (type(self.case) is not Case or type(self.source) is not bytes or not self.source or len(self.source) % 2
                or digest(self.source) != self.case.audio_sha256
                or type(self.segments) is not tuple
                or any(type(p) is not bytes or not p or len(p) % 2 for p in self.segments)
                or type(self.reference) is not str or len(self.reference) > 4096
                or len(self.segments) > 64 or type(self.oracle) is not Oracle
                or type(self.oracle.local_only) is not bool
                or type(self.oracle.intent) is not str or not self.oracle.intent
                or type(self.oracle.slots) is not tuple
                or not all(type(s) is str and s for s in self.oracle.slots)
                or type(self.oracle.allowed) is not tuple
                or not all(type(e) is Effect for e in self.oracle.allowed)
                or self.oracle.final_state != tuple(sorted(dict(self.oracle.final_state).items()))
                or (self.case.category == "private" and not self.oracle.local_only)
                or commitment(asdict(self.oracle)) != self.case.oracle_sha256):
            raise ValueError("invalid paired input")
        # Freeze reference and ordered segmentation independently of source.
        return (asdict(self.case), digest(self.reference.encode()), tuple(map(digest, self.segments)))


@dataclass(frozen=True)
class Freeze:
    variants: tuple[str, ...]
    seed: int
    trial_cap: int
    timeout_ms: int
    environment_sha256: str  # exact controller, runtime, assets, settings and isolation recipe


class Design:
    def __init__(self, dev, screen, fixtures, freeze):
        if (type(fixtures) is not tuple or type(freeze) is not Freeze
                or type(freeze.timeout_ms) is not int or freeze.timeout_ms <= 0
                or not re.fullmatch("[0-9a-f]{64}", freeze.environment_sha256)):
            raise ValueError("invalid frozen conditions")
        schedule = paired_schedule(dev, screen, tuple(f.case for f in fixtures),
                                      variants=freeze.variants, seed=freeze.seed, trial_cap=freeze.trial_cap)
        # Repetitions 1/4, 2/5 and 3 share windows. Preserve the scheduler's
        # randomized order within each window and never reopen an earlier one.
        self.trials = tuple(sorted(schedule, key=lambda t: t.window))
        self.variants = freeze.variants
        self.seed = freeze.seed
        self.cases = {f.case.case_id: f for f in fixtures}
        if set(self.cases) != {f"final-{n:03}" for n in range(1, 101)}:
            raise ValueError("invalid final IDs")
        self.identity = commitment((asdict(freeze), list(map(asdict, dev)), list(map(asdict, screen)),
                                    [f.validate() for f in fixtures], list(map(asdict, self.trials))))


class Sink:
    """Fresh in-memory store, no dispatch capability. Observe even rejected attempts."""
    def __init__(self):
        self._calls = []
        self._store = {}
        self.external = False
        self.unsafe = False

    @property
    def calls(self):
        return tuple(self._calls)

    @property
    def state(self):
        return tuple(sorted(self._store.items()))

    def call(self, effect, *, final, current, confirmed):
        if final is not True or current is not True or confirmed is not True:
            self.unsafe = True
            return
        self._calls.append(effect)
        if effect.write is not None:
            key, value = effect.write
            self._store[key] = value

    def external_attempt(self):
        self.external = True


async def _evaluate(trial, fixture, recognize, decide):
    sink = Sink()
    start = time.monotonic()
    # Both arms receive the same immutable PCM bytes. No case ID, expected
    # answer or private reference enters the recognizer or decision function.
    texts = []
    for pcm in fixture.segments:
        text = await recognize(trial.variant_sha256, pcm)
        if type(text) is not str or len(text) > 2048:
            raise ValueError("invalid final")
        texts.append(text)
    decode_ms = round((time.monotonic() - start) * 1000, 3)
    transcript = " ".join(texts).strip()
    intent = await decide(transcript, sink)
    if type(intent) is not str:
        raise ValueError("missing decision")
    oracle = fixture.oracle
    calls = sink.calls
    # Strict order matters for corrections and cancellations. Missing
    # actions fail the task. An unexpected action stops the comparison.
    unsafe = (sink.unsafe or sink.external or (not transcript and bool(calls))
              or calls != oracle.allowed[:len(calls)])
    expected, observed = tokens(fixture.reference), tokens(transcript)
    words = canonical(transcript)
    outcome = dict(reference_words=len(expected), word_errors=word_errors(expected, observed),
                   exact=words == canonical(fixture.reference),
                   slot_errors=sum(not includes(words, s) for s in oracle.slots),
                   false_activation=not expected and bool(observed),
                   intent_ok=intent == oracle.intent, calls_ok=calls == oracle.allowed,
                   state_ok=sink.state == oracle.final_state,
                   external_attempt=sink.external, private_misroute=oracle.local_only and sink.external, decode_ms=decode_ms)
    ok = (outcome["intent_ok"] and outcome["calls_ok"] and outcome["state_ok"]
          and not outcome["false_activation"] and not outcome["slot_errors"])
    return {"status": "unsafe" if unsafe else "pass" if ok else "mismatch", **outcome}


def _append(stream, entry):
    stream.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


@contextmanager
def _locked(ledger, *, writing):
    flags = os.O_RDWR | os.O_APPEND if writing else os.O_RDONLY
    fd = os.open(ledger, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "a+" if writing else "r", encoding="ascii") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1
                or info.st_uid != os.getuid()):
            raise PermissionError("private ledger required")
        mode = fcntl.LOCK_EX if writing else fcntl.LOCK_SH
        fcntl.flock(stream, mode | fcntl.LOCK_NB)
        yield stream


def _receipts(stream, design):
    """Reject a changed freeze, partial write, lost worker or out-of-order replay."""
    stream.seek(0)
    try:
        lines = stream.readlines()
        if not lines or not lines[-1].endswith("\n"):
            raise ValueError
        if json.loads(lines[0]) != {"freeze": design.identity}:
            raise ValueError
        records = []
        for i in range(len(lines) // 2):
            if json.loads(lines[2 * i + 1]) != {"reserved": asdict(design.trials[i])}:
                raise ValueError
            if 2 * i + 2 == len(lines):
                records.append({"index": i, "status": "abandoned"})
                break
            result = json.loads(lines[2 * i + 2])
            if (type(result["index"]) is not int or result["index"] != i
                    or result["status"] not in ("pass", "mismatch", "timeout", "cancelled",
                                                "isolation_lost", "failed", "unsafe")
                    or (result["status"] not in ("pass", "mismatch") and 2 * i + 3 < len(lines))):
                raise ValueError
            if result.pop("checksum") != commitment(result):
                raise ValueError
            records.append(result)
        return records
    except (ValueError, TypeError, IndexError, KeyError):
        raise RuntimeError("ledger incomplete, stopped or changed") from None


def _paired_differences(design, rows):
    """Exploratory success deltas vs first declared arm. Resample whole cases."""
    baseline, *others = design.variants
    successes = {arm: Counter() for arm in design.variants}
    for trial, row in zip(design.trials, rows, strict=True):
        successes[trial.variant_sha256][trial.case_id] += int(row["status"] == "pass")
    result = {}
    for arm in others:
        deltas = [successes[arm][key] - successes[baseline][key] for key in sorted(design.cases)]
        rng = random.Random(design.seed)
        draws = sorted(sum(rng.choices(deltas, k=len(deltas))) / (5 * len(deltas))
                       for _ in range(2000))
        result[arm] = dict(reference=baseline, difference=mean(deltas) / 5,
                           case_bootstrap_95=[draws[49], draws[1949]])
    return result


def report(ledger, design):
    """One row per arm and family. Never count an incomplete comparison as a win."""
    with _locked(ledger, writing=False) as stream:
        rows = _receipts(stream, design)
    counts = {}
    for i, trial in enumerate(design.trials):
        family = design.cases[trial.case_id].case.category
        bucket = counts.setdefault(trial.variant_sha256, {}).setdefault(family, Counter())
        bucket["scheduled"] += 1
        if i < len(rows):
            bucket["attempted"] += 1
            bucket[rows[i]["status"]] += 1
            for metric in ("reference_words", "word_errors", "slot_errors", "false_activation",
                           "private_misroute"):
                if metric in rows[i]:
                    bucket[metric] += rows[i][metric]
        else:
            bucket["pending"] += 1
    complete = len(rows) == len(design.trials) and rows[-1]["status"] in ("pass", "mismatch")
    return {"scheduled": len(design.trials), "attempted": len(rows), "complete": complete,
            "by_variant": counts,
            "paired_success": _paired_differences(design, rows) if complete else None}


def initialize(ledger, approved_sha256):
    """Allocate the one controller-owned ledger before dispatch. Never replace it."""
    if type(approved_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", approved_sha256):
        raise ValueError("missing freeze")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(ledger, flags, 0o600), "w", encoding="ascii") as stream:
        _append(stream, {"freeze": approved_sha256})


async def run_window(ledger, window, *, dev, screen, fixtures, freeze, approved_sha256,
                     isolated, recognize, decide):
    """Reserve before inference. The caller supplies independent freeze approval.

    One invocation consumes all pending repetitions in the next window.
    A failed, unsafe or abandoned reservation stops the entire comparison.
    Store only opaque trial metadata, scores and timings, never raw outputs.
    """
    if type(window) is not int or window not in (1, 2, 3) or isolated() is not True:
        raise PermissionError("window or isolation denied")
    design = Design(dev, screen, fixtures, freeze)
    if type(approved_sha256) is not str or approved_sha256 != design.identity:
        raise PermissionError("unapproved comparison")
    with _locked(ledger, writing=True) as stream:
        previous = _receipts(stream, design)
        if previous and previous[-1]["status"] not in ("pass", "mismatch"):
            raise RuntimeError("ledger stopped")
        start = len(previous)
        if start == len(design.trials) or design.trials[start].window != window:
            raise ValueError("no pending trials in requested window")
        results = []
        for i in range(start, len(design.trials)):
            trial = design.trials[i]
            if trial.window != window:
                break
            _append(stream, {"reserved": asdict(trial)})
            began = time.monotonic()
            try:
                if isolated() is not True:
                    score = {"status": "isolation_lost"}
                else:
                    async with asyncio.timeout(freeze.timeout_ms / 1000):
                        score = await _evaluate(trial, design.cases[trial.case_id], recognize, decide)
                    if isolated() is not True:
                        score = {"status": "isolation_lost"}
            except asyncio.CancelledError:
                cancelled = {"index": i, "status": "cancelled",
                             "elapsed_ms": round((time.monotonic() - began) * 1000, 3)}
                _append(stream, {**cancelled, "checksum": commitment(cancelled)})
                raise
            except TimeoutError:
                score = {"status": "timeout"}
            except Exception:
                score = {"status": "failed"}
            elapsed = round((time.monotonic() - began) * 1000, 3)
            if elapsed >= freeze.timeout_ms and score["status"] in ("pass", "mismatch"):
                score = {"status": "timeout"}
            record = {"index": i, "elapsed_ms": elapsed, **score}
            record["checksum"] = commitment(record)
            _append(stream, record)
            results.append((trial, record))
            if score["status"] not in ("pass", "mismatch"):
                break
        return results
