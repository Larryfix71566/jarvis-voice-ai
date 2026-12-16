"""Synthetic shadow checks only. No account, provider, app or durable store."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from jarvis.subscription_allowance import Observation, Pool, ShadowAllowance, Window

POOL = Pool("acct1", "workspace1", "plus")
BALANCES = {"five_hour": Window(800, 200), "weekly": Window(500, 800)}
COST = {"five_hour": 100, "weekly": 100}


def reading(at=100, **changes):
    return replace(Observation(POOL, at, "manual", BALANCES.copy(), True, True, True), **changes)


def session(pool=POOL, **changes):
    defaults = {"freshness_s": 60, "hold_ttl_s": 20, "floor_bp": 100}
    return ShadowAllowance(pool, **{**defaults, **changes})


def reserve(book, task="unit", cost=COST, pool=POOL, **changes):
    settings = {"activity": "codex", "privacy": "public", "billing": "subscription_standard", "now": 100}
    return book.reserve(pool, task, cost, **{**settings, **changes})


def test_both_clients_compete_for_one_balance_and_keep_review_headroom():
    book = session()
    assert book.observe(reading(), now=100)
    assert book.observe(reading(source="official"), now=100)
    start = Barrier(12)

    def run(i):
        start.wait(timeout=5)
        return reserve(book, str(i), activity="codex" if i % 2 else "chatgpt_reasoning")

    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(run, range(12)))
    assert results.count("shadow_reserved") == 4
    assert results.count("insufficient") == 8


def test_reset_needs_a_fresh_reading_and_does_not_restore_weekly_capacity():
    book = session(freshness_s=500)
    assert book.observe(reading(), now=100)
    assert reserve(book, now=200) == "refresh"
    reset = {"five_hour": Window(10_000, 400), "weekly": Window(10_000, 800)}
    assert not book.observe(reading(200, windows=reset), now=200)
    assert reserve(book, now=200) == "refresh"
    reset["weekly"] = Window(125, 800)
    assert book.observe(reading(201, windows=reset), now=201)
    assert reserve(book, now=201) == "insufficient"


def test_holds_survive_external_usage_refresh_and_require_explicit_reconciliation():
    book = session()
    snap = reading()
    assert book.observe(snap, now=100)
    cost = COST.copy()
    assert reserve(book, cost=cost) == "shadow_reserved"
    snap.windows.clear()
    cost.clear()
    assert reserve(book) == "duplicate"
    lower = reading(110, windows={**BALANCES, "weekly": Window(250, 800)})
    assert book.observe(lower, now=110)
    assert reserve(book, "two", now=110) == "insufficient"
    assert reserve(book, "two", now=120) == "reconcile"
    assert book.observe(replace(lower, observed_at=121), now=121, reconciled=("unit",))
    assert reserve(book, now=121) == "duplicate"
    assert reserve(book, "two", now=121) == "shadow_reserved"


@pytest.mark.parametrize("bad", [("missing",), ("unit", "unit"), ("unit", "missing")])
def test_reconciliation_never_partially_refunds(bad):
    book = session()
    assert book.observe(reading(), now=100)
    assert reserve(book) == "shadow_reserved"
    assert not book.observe(reading(105), now=105, reconciled=bad)
    assert book.observe(reading(106), now=106)
    assert reserve(book, "second", now=120) == "reconcile"


def test_unknown_stale_clock_rollback_conflict_and_newer_recovery():
    book = session()
    assert reserve(book) == "refresh"
    assert book.observe(reading(), now=100)
    assert reserve(book, now=99) == "refresh"
    assert reserve(book, now=160) == "refresh"
    assert not book.observe(reading(161), now=160)
    assert book.observe(reading(161), now=161)
    assert not book.observe(reading(161, windows={**BALANCES, "weekly": Window(1, 800)}), now=161)
    assert not book.observe(reading(161), now=161)
    assert reserve(book, now=161) == "refresh"
    assert book.observe(reading(162), now=162)
    assert reserve(book, now=162) == "shadow_reserved"


@pytest.mark.parametrize(
    "change",
    [
        {"subscription_confirmed": None},
        {"rollout_confirmed": False},
        {"paid_extras_blocked": 1},
        {"source": "estimate"},
        {"windows": {}},
        {"windows": {**BALANCES, "weekly": Window(True, 800)}},
        {"windows": {**BALANCES, "weekly": Window(10_001, 800)}},
        {"windows": {**BALANCES, "weekly": Window(-1, 800)}},
        {"windows": {**BALANCES, "weekly": Window(500, 101)}},
    ],
)
def test_bad_or_unverified_reading_invalidates_previous_headroom(change):
    book = session()
    assert book.observe(reading(), now=100)
    assert not book.observe(reading(102, **change), now=102)
    assert not book.observe(reading(101), now=102)
    assert reserve(book, now=102) == "refresh"


@pytest.mark.parametrize(
    "change",
    [
        {"activity": "instant"},
        {"activity": "dot"},
        {"activity": "unknown"},
        {"privacy": "confidential"},
        {"privacy": "local_only"},
        {"privacy": None},
        {"billing": "credits"},
        {"billing": "fast"},
        {"billing": "direct_api"},
        {"billing": None},
    ],
)
def test_no_implicit_free_or_paid_path(change):
    book = session()
    assert book.observe(reading(), now=100)
    assert reserve(book, **change) == "ineligible"
    assert reserve(book, activity="delegated_codex") == "shadow_reserved"


@pytest.mark.parametrize("plan", ["pro", "business_premium"])
def test_independent_feature_limit_and_identity(plan):
    pool = replace(POOL, plan=plan)
    book = session(pool, extra_limits=("feature",))
    obs = reading(pool=pool, windows={"weekly": Window(1000, 800), "feature": Window(150, 190)})
    assert book.observe(obs, now=100)
    for other in (replace(pool, workspace="w2"), replace(pool, account="a2")):
        assert not book.observe(replace(obs, pool=other), now=100)
        assert reserve(book, pool=other) == "ineligible"
    assert reserve(book, pool=pool, cost={"weekly": 10}) == "invalid_estimate"
    assert reserve(book, pool=pool, cost={"weekly": 1, "feature": 51}) == "insufficient"
    assert reserve(book, pool=pool, cost={"weekly": 1, "feature": 50}) == "shadow_reserved"


@pytest.mark.parametrize(
    "cost",
    [
        None,
        {},
        {"weekly": 1},
        {**COST, "weekly": 0},
        {**COST, "weekly": True},
        {**COST, "weekly": float("nan")},
    ],
)
def test_reject_incomplete_and_malformed_estimates(cost):
    book = session()
    assert book.observe(reading(), now=100)
    assert reserve(book, cost=cost) == "invalid_estimate"


def test_unknown_plan_and_invalid_policy():
    with pytest.raises(ValueError):
        session(replace(POOL, plan="unknown"))
    with pytest.raises(ValueError):
        session(floor_bp=-1)
    with pytest.raises(ValueError):
        session(extra_limits=("weekly",))


def test_unavailable_reading_blocks_cached_capacity():
    book = session()
    assert book.observe(reading(), now=100)
    assert not book.observe(None, now=110)
    assert not book.observe(reading(105), now=110)
    assert reserve(book, now=110) == "refresh"
    assert book.observe(reading(111), now=111)


def test_business_standard_requires_both_windows_and_no_refund_from_old_evidence():
    pool = replace(POOL, plan="business_standard")
    book = session(pool)
    assert not book.observe(reading(pool=pool, windows={"weekly": Window(800, 800)}), now=100)
    assert book.observe(reading(101, pool=pool), now=101)
    assert reserve(book, pool=pool, now=110) == "shadow_reserved"
    assert not book.observe(reading(109, pool=pool), now=110, reconciled=("unit",))
    assert book.observe(reading(111, pool=pool), now=111)
    assert reserve(book, "two", pool=pool, now=130) == "reconcile"
