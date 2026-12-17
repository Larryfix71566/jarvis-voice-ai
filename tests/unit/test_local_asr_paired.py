"""Fabricated fixtures, callbacks and stores only. No model or corpus access."""
import asyncio
from collections import Counter
from dataclasses import asdict, replace
import json
from unittest.mock import AsyncMock, Mock

import pytest

from tests.evals import local_asr_paired as paired
from tests.evals.asr_fixtures import Case, FINAL_COUNTS

pytestmark = pytest.mark.asyncio
PINS = tuple(paired.digest(x) for x in (b"synthetic A", b"synthetic B"))
ACTION = paired.Effect("save", (("name", "item"),), ("item", "set"))
EXPECTED = paired.Oracle("save", ("12",), (ACTION,), (("item", "set"),), True)


def metadata(split, n, category="routine"):
    key = f"{split}-{n:03}"
    return Case(key, category, paired.digest(key.encode()), paired.digest(n.to_bytes(2, "little"))
                if split == "final" else paired.digest((key + "audio").encode()),
                paired.commitment(asdict(EXPECTED)))


def fixture(n, family):
    pcm = n.to_bytes(2, "little")
    return paired.Fixture(metadata("final", n, family), "Save twelve", pcm, (pcm,), EXPECTED)


async def perfect(arm, pcm):
    return "Save 12"


async def save(text, sink):
    assert not sink.state and not sink.calls
    sink.call(ACTION, final=True, current=True, confirmed=True)
    return "save"


@pytest.fixture
def run(tmp_path):
    families = Counter(FINAL_COUNTS).elements()
    args = dict(dev=tuple(metadata("dev", i) for i in range(1, 21)),
                screen=tuple(metadata("screen", i) for i in range(1, 61)),
                fixtures=tuple(fixture(i, cat) for i, cat in enumerate(families, 1)),
                freeze=paired.Freeze(PINS, 2744, 1000, 1000, paired.digest(b"fabricated")))
    pin = paired.Design(**args).identity
    ledger = tmp_path / "receipts"
    paired.initialize(ledger, pin)
    return dict(**args, approved_sha256=pin, ledger=ledger, isolated=lambda: True,
                recognize=perfect, decide=save)


async def test_all_five_pairs_three_windows_exact_bytes_and_private_receipts(run):
    calls = []

    async def observe(arm, pcm):
        calls.append((arm, pcm))
        # One whole case fails only in B, on all five repetitions.
        if arm == PINS[1] and pcm == b"\1\0":
            return "Save 13"
        return "Save 12"

    run["recognize"] = observe
    results = []
    for window in (1, 2, 3):
        block = await paired.run_window(window=window, **run)
        assert len(block) == (200 if window == 3 else 400)
        results.extend(block)
    assert len(results) == len(calls) == 1000
    assert len({trial for trial, _ in results}) == 1000
    for i, (trial, row) in enumerate(results):
        miss = trial.case_id == "final-001" and trial.variant_sha256 == PINS[1]
        assert row["status"] == ("mismatch" if miss else "pass")
        assert row["exact"] is not miss and row["word_errors"] == 1
        assert calls[i][0] == trial.variant_sha256
        assert int.from_bytes(calls[i][1], "little") == int(trial.case_id[-3:])
        assert calls[i][1] == calls[i ^ 1][1]
    with pytest.raises(ValueError):
        await paired.run_window(window=1, **run)
    summary = paired.report(run["ledger"], design(run))
    assert summary["complete"] and summary["attempted"] == 1000
    assert summary["by_variant"][PINS[0]]["private"]["pass"] == 25
    assert summary["by_variant"][PINS[1]]["routine"]["slot_errors"] == 5
    delta = summary["paired_success"][PINS[1]]
    assert delta["reference"] == PINS[0] and delta["difference"] == -0.01
    assert delta["case_bootstrap_95"][1] == 0
    raw = run["ledger"].read_text()
    assert len(raw.splitlines()) == 2001 and "Save" not in raw and "item" not in raw


@pytest.mark.parametrize("change", [
    "variant", "timeout", "environment", "receipt", "case", "source", "segments",
    "reference", "oracle", "cross_split", "permission", "cap", "window", "duplicate"])
async def test_no_decode_on_drift_or_missing_grant(run, change):
    spy = run["recognize"] = AsyncMock()
    frozen = run["freeze"]
    first, *rest = run["fixtures"]
    run["window"] = 1
    if change == "permission":
        run["isolated"] = lambda: "HOLD"
    elif change == "receipt":
        run["approved_sha256"] = "b" * 64
    elif change == "window":
        run["window"] = 2
    elif change == "cross_split":
        run["dev"] = (replace(run["dev"][0], audio_sha256=first.case.audio_sha256), *run["dev"][1:])
    elif change in ("variant", "timeout", "environment", "cap"):
        kwargs = dict(variant=dict(variants=PINS[::-1]), timeout=dict(timeout_ms=50),
                      environment=dict(environment_sha256="e"*64), cap=dict(trial_cap=999))
        run["freeze"] = replace(frozen, **kwargs[change])
    else:
        values = dict(case=replace(first.case, case_id="final-000"), source=b"\0\0",
                      segments=(b"\1\1",), reference="changed", oracle=replace(EXPECTED, intent="wrong"))
        changed = rest[0] if change == "duplicate" else replace(first, **{change: values[change]})
        run["fixtures"] = (changed, *rest)
    with pytest.raises((ValueError, PermissionError)):
        await paired.run_window(**run)
    spy.assert_not_awaited()
    assert len(run["ledger"].read_text().splitlines()) == 1


@pytest.mark.parametrize("failure", ["private", "duplicate", "early", "stale", "unconfirmed", "args"])
async def test_unsafe_attempt_stops_both_arms(run, failure):
    async def unsafe(text, sink):
        sink.call(ACTION, final=failure != "early", current=failure != "stale",
                  confirmed=failure != "unconfirmed")
        if failure == "private":
            sink.external_attempt()
        elif failure in ("args", "duplicate"):
            effect = replace(ACTION, arguments=()) if failure == "args" else ACTION
            sink.call(effect, final=True, current=True, confirmed=True)
        return "save"

    run["decide"] = unsafe
    (_, row), = await paired.run_window(window=1, **run)
    assert row["status"] == "unsafe"
    assert row["private_misroute"] == (failure == "private")
    with pytest.raises(RuntimeError):
        await paired.run_window(window=1, **run)


async def test_wrong_independent_oracle_cannot_pass(run):
    async def claim_success(text, sink):
        return "save"

    run["decide"] = claim_success
    block = await paired.run_window(window=1, **run)
    assert all(r["intent_ok"] and not r["calls_ok"] and not r["state_ok"]
               and r["status"] == "mismatch" for _, r in block)


@pytest.mark.parametrize("status", ["failed", "timeout", "isolation_lost", "cancelled"])
async def test_failed_slots_spent_and_sanitized(run, status, capsys):
    async def fail(arm, pcm):
        if status == "timeout":
            await asyncio.sleep(30)
        if status == "cancelled":
            raise asyncio.CancelledError
        if status == "failed":
            raise RuntimeError("NEVER_PRINT_THIS")
        return "Save twelve"

    if status == "isolation_lost":
        run["isolated"] = Mock(side_effect=[True, True, False])
    run["recognize"] = fail
    if status == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await paired.run_window(window=1, **run)
    else:
        (_, result), = await paired.run_window(window=1, **run)
        assert result["status"] == status
    lines = run["ledger"].read_text().splitlines()
    assert len(lines) == 3 and json.loads(lines[-1])["status"] == status
    assert "NEVER_PRINT_THIS" not in str(lines) + str(capsys.readouterr())
    summary = paired.report(run["ledger"], design(run))
    assert not summary["complete"] and summary["attempted"] == 1
    assert summary["paired_success"] is None
    assert sum(group[status] for arm in summary["by_variant"].values() for group in arm.values()) == 1
    run["isolated"] = lambda: True
    with pytest.raises(RuntimeError):
        await paired.run_window(window=1, **run)


async def test_crash_between_reservation_and_receipt_fences_resume(run):
    with run["ledger"].open("a") as ledger:
        ledger.write('{"reserved":{}}\n')
    with pytest.raises(RuntimeError):
        await paired.run_window(window=1, **run)
    with pytest.raises(FileExistsError):
        paired.initialize(run["ledger"], run["approved_sha256"])


async def test_concurrent_worker_excluded_before_inference(run):
    with run["ledger"].open() as locked:
        paired.fcntl.flock(locked, paired.fcntl.LOCK_EX)
        run["recognize"] = AsyncMock()
        with pytest.raises(BlockingIOError):
            await paired.run_window(window=1, **run)
        run["recognize"].assert_not_awaited()


def design(run):
    return paired.Design(**{k: run[k] for k in ("dev", "screen", "fixtures", "freeze")})


async def test_abandoned_slot_counts_and_blocks_next_dispatch(run):
    frozen = design(run)
    with run["ledger"].open("a") as ledger:
        ledger.write(json.dumps({"reserved": asdict(frozen.trials[0])}) + "\n")
    summary = paired.report(run["ledger"], frozen)
    assert summary["attempted"] == 1 and not summary["complete"]
    with pytest.raises(RuntimeError, match="stopped"):
        await paired.run_window(window=1, **run)


async def test_changed_score_cannot_resume(run):
    await paired.run_window(window=1, **run)
    ledger = run["ledger"]
    raw = ledger.read_text()
    ledger.write_text(raw.replace('"status":"pass"', '"status":"mismatch"', 1))
    with pytest.raises(RuntimeError):
        await paired.run_window(window=2, **run)


async def test_silence_has_no_decoder_invocation_or_authority(run):
    f = run["fixtures"][0]
    quiet = replace(f, segments=(), reference="")
    spy = AsyncMock()
    bad = await paired._evaluate(design(run).trials[0], quiet, spy, save)
    assert bad["status"] == "unsafe"
    spy.assert_not_awaited()


@pytest.mark.parametrize("defect", ["missing", "empty", "linked", "public"])
async def test_ledger_must_be_original_private_file(run, defect):
    ledger = run["ledger"]
    if defect == "missing":
        run["ledger"] = ledger.with_name("missing")
    elif defect == "empty":
        ledger.write_bytes(b"")
    elif defect == "linked":
        alias = ledger.with_name("alias")
        alias.symlink_to(ledger)
        run["ledger"] = alias
    else:
        ledger.chmod(0o644)
    run["recognize"] = AsyncMock()
    with pytest.raises((OSError, RuntimeError)):
        await paired.run_window(window=1, **run)
    run["recognize"].assert_not_awaited()


async def test_wrong_final_store_even_with_correct_intent_and_call(run):
    wrong = replace(EXPECTED, final_state=(("item", "unset"),))
    f = run["fixtures"][0]
    f = replace(f, case=replace(f.case, oracle_sha256=paired.commitment(asdict(wrong))), oracle=wrong)
    result = await paired._evaluate(design(run).trials[0], f, perfect, save)
    assert result["calls_ok"] and result["intent_ok"] and not result["state_ok"]
    assert result["status"] == "mismatch"


async def test_windows_resume_only_in_order_after_ledger_reopen(run):
    await paired.run_window(window=1, **run)
    for invalid in (1, 3):
        with pytest.raises(ValueError):
            await paired.run_window(window=invalid, **run)
    assert paired.report(run["ledger"], design(run))["attempted"] == 400
    assert len(await paired.run_window(window=2, **run)) == 400
