"""Synthetic shadow checks only. No account, provider, app or durable store."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from jarvis.subscription_allowance import (
    ActivityEvidence,
    Observation,
    Pool,
    ShadowAllowance,
    Window,
)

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


def evidence(**changes):
    return replace(
        ActivityEvidence(
            pool=POOL,
            task="unit",
            observed_at=100,
            requested="codex",
            effective="codex",
            privacy="public",
            authentication="subscription",
            billing="subscription",
            speed="standard",
            allowance="shared",
            eligible=True,
            credits_blocked=True,
            auto_reload_blocked=True,
            paid_resets_blocked=True,
            separate_charges_blocked=True,
            api_fallback_blocked=True,
        ),
        **changes,
    )


@pytest.mark.parametrize(
    ("requested", "effective"), [("instant", "instant_text"), ("dot", "independent_dot")]
)
def test_only_explicit_exclusions_avoid_a_hold_and_escalation_still_counts(requested, effective):
    book = session()
    assert book.observe(reading(), now=100)
    item = evidence(requested=requested, effective=effective, allowance="excluded")
    assert book.reserve_activity("unit", item, {}, now=100) == "outside_shared"
    assert book.reserve_activity("unit", replace(item, allowance="shared"), {}, now=100) == "ineligible"
    assert book.reserve_activity("unit", item, COST, now=100) == "invalid_estimate"
    resolved = "chatgpt_reasoning" if requested == "instant" else "codex"
    escalated = replace(item, effective=resolved)
    assert book.reserve_activity("unit", escalated, COST, now=100) == "ineligible"
    full = {"five_hour": 700, "weekly": 400}
    assert (
        book.reserve_activity("unit", replace(escalated, allowance="shared"), full, now=100)
        == "shadow_reserved"
    )
    assert book.reserve_activity("unit", item, {}, now=100) == "duplicate"
    assert reserve(book, "next") == "insufficient"


@pytest.mark.parametrize(
    "change",
    [
        {"pool": replace(POOL, account="other")},
        {"pool": replace(POOL, workspace="other")},
        {"pool": replace(POOL, plan="pro")},
        {"pool": replace(POOL, provider="other")},
        {"task": "other"},
        {"observed_at": 101},
        {"observed_at": 40},
        {"observed_at": True},
        {"privacy": "local_only"},
        {"privacy": "confidential"},
        {"privacy": None},
        {"authentication": "api_key"},
        {"authentication": None},
        {"speed": "fast"},
        {"speed": None},
        {"billing": "purchased_credits"},
        {"billing": "paid_reset"},
        {"billing": "paid_feature"},
        {"billing": "direct_api"},
        {"billing": "indirect_api"},
        {"billing": None},
        {"allowance": None},
        {"allowance": "excluded"},
        {"requested": "unknown"},
        {"effective": None},
        {"requested": "instant", "effective": "codex"},
        {"requested": "dot", "effective": "unknown"},
        {"requested": "codex", "effective": "independent_dot", "allowance": "excluded"},
        {"effective": []},
        {"requested": {}},
    ],
)
def test_uncertain_or_mismatched_evidence_never_reserves_or_reveals_inputs(change):
    book = session()
    assert book.observe(reading(), now=100)
    assert book.reserve_activity("unit", evidence(**change), COST, now=100) == "ineligible"
    assert book.reserve_activity("unit", evidence(), COST, now=100) == "shadow_reserved"


@pytest.mark.parametrize(
    "field",
    [
        "eligible",
        "credits_blocked",
        "auto_reload_blocked",
        "paid_resets_blocked",
        "separate_charges_blocked",
        "api_fallback_blocked",
    ],
)
@pytest.mark.parametrize("value", [False, None, 1])
def test_exclusions_and_metered_work_both_require_verified_billing_controls(field, value):
    book = session()
    assert book.observe(reading(), now=100)
    flags = {field: value}
    assert book.reserve_activity("unit", evidence(**flags), COST, now=100) == "ineligible"
    item = evidence(requested="dot", effective="independent_dot", allowance="excluded", **flags)
    assert book.reserve_activity("unit", item, {}, now=100) == "ineligible"


def test_exclusion_cannot_bypass_rollout_staleness_or_clock_checks():
    book = session()
    item = evidence(requested="instant", effective="instant_text", allowance="excluded")
    assert book.reserve_activity("unit", item, {}, now=100) == "refresh"
    assert not book.observe(reading(101, rollout_confirmed=False), now=101)
    assert book.reserve_activity("unit", replace(item, observed_at=101), {}, now=101) == "refresh"
    assert book.observe(reading(102), now=102)
    assert book.reserve_activity("unit", item, {}, now=102) == "ineligible"
    assert book.reserve_activity("unit", replace(item, observed_at=102), {}, now=103) == "outside_shared"
    assert book.reserve_activity("unit", replace(item, observed_at=102), {}, now=102) == "refresh"
    assert book.reserve_activity("unit", replace(item, observed_at=162), {}, now=162) == "refresh"


@pytest.mark.parametrize("feature", ["voice", "image"])
def test_feature_requires_its_own_limit_in_addition_to_shared_windows(feature):
    item = evidence(requested=feature, effective=feature)
    book = session()
    assert book.observe(reading(), now=100)
    assert book.reserve_activity("unit", item, COST, now=100) == "ineligible"
    book = session(extra_limits=("voice", "image"))
    windows = {**BALANCES, "voice": Window(150, 190), "image": Window(150, 190)}
    assert book.observe(reading(windows=windows), now=100)
    assert book.reserve_activity("unit", item, COST, now=100) == "invalid_estimate"
    assert book.reserve_activity("unit", item, {**COST, feature: 51}, now=100) == "insufficient"
    assert book.reserve_activity("unit", item, {**COST, feature: 50}, now=100) == "shadow_reserved"
    other = "image" if feature == "voice" else "voice"
    next_item = evidence(task="other", requested=other, effective=other)
    assert book.reserve_activity("other", next_item, {**COST, other: 50}, now=100) == "shadow_reserved"
    assert (
        book.reserve_activity("text", evidence(task="text"), {**COST, "weekly": 201}, now=100)
        == "insufficient"
    )


def test_delegation_and_direct_clients_share_one_atomic_reservation_path():
    book = session()
    assert book.observe(reading(), now=100)
    gate = Barrier(12)
    pairs = [
        ("dot", "chatgpt"),
        ("dot", "codex"),
        ("instant", "chatgpt_reasoning"),
        ("codex", "codex"),
        ("chatgpt_reasoning", "chatgpt_reasoning"),
    ]

    def run(i):
        requested, effective = pairs[i % len(pairs)]
        task = str(i)
        item = evidence(task=task, requested=requested, effective=effective)
        gate.wait(timeout=5)
        return book.reserve_activity(task, item, COST, now=100)

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(run, range(12)))
    assert results.count("shadow_reserved") == 4
    assert results.count("insufficient") == 8


@pytest.mark.parametrize(
    ("requested", "effective"),
    [
        ("dot", "chatgpt"),
        ("dot", "codex"),
        ("instant", "chatgpt_reasoning"),
        ("codex", "codex"),
        ("chatgpt_reasoning", "chatgpt_reasoning"),
    ],
)
def test_metered_outcomes_share_duplicate_and_reconciliation_state(requested, effective):
    book = session()
    assert book.observe(reading(), now=100)
    item = evidence(requested=requested, effective=effective)
    assert book.reserve_activity("unit", item, COST, now=100) == "shadow_reserved"
    assert reserve(book) == "duplicate"
    assert book.observe(reading(101), now=101, reconciled=("unit",))
    assert book.reserve_activity("unit", replace(item, observed_at=101), COST, now=101) == "duplicate"
    assert reserve(book, "other", cost={"weekly": 400, "five_hour": 700}, now=101) == "shadow_reserved"


def test_feature_work_still_requires_all_general_limits_and_fresh_evidence():
    book = session(extra_limits=("model", "voice"))
    windows = {**BALANCES, "model": Window(130, 200), "voice": Window(500, 200)}
    assert book.observe(reading(windows=windows), now=100)
    item = evidence(requested="voice", effective="voice")
    cost = {**COST, "voice": 5}
    assert book.reserve_activity("unit", item, cost, now=100) == "invalid_estimate"
    assert book.reserve_activity("unit", item, {**cost, "model": 31}, now=100) == "insufficient"
    assert book.reserve_activity("unit", item, {**cost, "model": 30}, now=100) == "shadow_reserved"
    assert (
        book.reserve_activity("text", evidence(task="text"), {**COST, "model": 1}, now=100)
        == "insufficient"
    )
    assert book.observe(None, now=101) is False
    assert (
        book.reserve_activity(
            "text", evidence(task="text", observed_at=101), {**COST, "model": 1}, now=101
        )
        == "refresh"
    )


TEAM = Pool("organization", "work", "team", "anthropic")
WINDOWS = {"seat_a": Window(500, 110), "seat_b": Window(500, 150),
           "org_day": Window(200, 200), "org_week": Window(500, 700)}


def team_read(at=100, **changes):
    return replace(Observation(TEAM, at, "official", WINDOWS.copy(), True, True, True, True),
                   **changes)


def team_hold(book, seat, task, now=100, **changes):
    costs = {"seat_" + seat: 100, "org_day": 100, "org_week": 100}
    args = {"privacy": "public", "billing": "subscription_standard", "amounts_bp": costs}
    return book.reserve_team(TEAM, seat, task, now=now, **{**args, **changes})


def test_two_seats_race_for_one_remaining_shared_reservation():
    book = session(TEAM, seats=("a", "b"), shared_caps=True)
    assert book.observe(team_read(), now=100)
    barrier = Barrier(2)

    def compete(seat):
        barrier.wait()
        return team_hold(book, seat, seat)

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(compete, ("a", "b")))
    assert sorted(results) == ["insufficient", "shadow_reserved"]
    winner = "ab"[results.index("shadow_reserved")]
    assert team_hold(book, "b" if winner == "a" else "a", winner) == "duplicate"
    windows = dict(WINDOWS, seat_a=Window(1000, 180), org_day=Window(100, 200))
    assert book.observe(team_read(110, windows=windows), now=110, reconciled=(winner,))
    assert team_hold(book, "a", "fresh", 110) == "insufficient"
    assert team_hold(book, "b", "fresh", 110) == "insufficient"


@pytest.mark.parametrize("limit", ["seat_a", "org_day", "org_week"])
def test_each_window_can_block(limit):
    book = session(TEAM, seats=("a", "b"), shared_caps=True)
    windows = {**WINDOWS, limit: replace(WINDOWS[limit], remaining_bp=0)}
    assert book.observe(team_read(windows=windows), now=100)
    assert team_hold(book, "a", "x") == "insufficient"
    expected = "shadow_reserved" if limit == "seat_a" else "insufficient"
    assert team_hold(book, "b", "y") == expected


@pytest.mark.parametrize("bad", [None, team_read(shared_caps=None), team_read(shared_caps=False),
                                 team_read(paid_extras_blocked=False), team_read(40),
                                 team_read(windows={"seat_a": WINDOWS["seat_a"]})])
def test_team_requires_complete_fresh_unpaid_evidence(bad):
    book = session(TEAM, seats=("a", "b"), shared_caps=True)
    assert not book.observe(bad, now=100)
    assert team_hold(book, "a", "x") == "refresh"


def test_verified_seat_only_plan_and_no_cross_seat_spending():
    with pytest.raises(ValueError):
        session(TEAM, seats=("a",))
    book = session(TEAM, seats=("a", "b"), shared_caps=False)
    windows = {k: v for k, v in WINDOWS.items() if k.startswith("seat_")}
    assert book.observe(team_read(shared_caps=False, windows=windows), now=100)
    assert reserve(book, pool=TEAM) == "ineligible"
    assert team_hold(book, "a", "x", amounts_bp={"seat_b": 100}) == "invalid_estimate"
    assert team_hold(book, "a", "x", billing="credits") == "ineligible"
    assert team_hold(book, "a", "x", amounts_bp={"seat_a": 100}) == "shadow_reserved"


def test_review_is_separate_and_never_replenishes_coding_capacity():
    book = session()
    assert book.observe(reading(), now=100)
    item = evidence(requested="safety_review", effective="safety_review", allowance="excluded")
    assert book.reserve_activity("unit", item, {}, now=100) == "safety_review"
    for delta in [{"eligible": False}, {"allowance": "unknown"}, {"effective": "codex"}]:
        assert book.reserve_activity("unit", replace(item, **delta), {}, now=100) == "ineligible"
    assert reserve(book, cost={"five_hour": 100, "weekly": 401}) == "insufficient"


def test_team_reconciliation_releases_only_covered_hold_once():
    book = session(TEAM, seats=("a", "b"), shared_caps=True)
    assert book.observe(team_read(), now=100)
    assert team_hold(book, "a", "one") == "shadow_reserved"
    assert book.observe(team_read(101), now=101)
    assert team_hold(book, "b", "two", 101) == "insufficient"
    assert book.observe(team_read(102), now=102, reconciled=("one",))
    assert team_hold(book, "b", "two", 102) == "shadow_reserved"
    assert not book.observe(team_read(103), now=103, reconciled=("one",))
    assert team_hold(book, "a", "three", 103) == "refresh"
