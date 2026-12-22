"""Unit tests for jarvis/council/config.py (MORTIMER_LLM_COUNCIL_PLAN.md D4,
D8.2.1, D9's key-present/fallback rules). No network."""

from __future__ import annotations

import pytest

from jarvis.council.config import (
    NoUsableProfilesError,
    resolve_members,
    should_shadow,
    tier_members,
)

REGISTRY_YAML = """
default: k-mid-1

profiles:
  - name: k-economy-1
    label: economy one
    provider: fixture_gateway
    model: economy-model-1
    identity: fixture_gateway/economy-model-1
    base_url: https://fixture.invalid/v1
    api_key_env: TESTKEY_ECON_1
    temperature: 0.2
    tier: economy
  - name: k-economy-2
    label: economy two
    provider: fixture_gateway
    model: economy-model-2
    identity: fixture_gateway/economy-model-2
    base_url: https://fixture.invalid/v1
    api_key_env: TESTKEY_ECON_2
    temperature: 0.2
    tier: economy
  - name: k-mid-1
    label: mid one
    provider: fixture_gateway
    model: mid-model-1
    identity: fixture_gateway/mid-model-1
    base_url: https://fixture.invalid/v1
    api_key_env: TESTKEY_MID_1
    temperature: 0.2
    tier: mid
  - name: k-frontier-1
    label: frontier one
    provider: fixture_gateway
    model: frontier-model-1
    identity: fixture_gateway/frontier-model-1
    base_url: https://fixture.invalid/v1
    api_key_env: TESTKEY_FRONTIER_1
    temperature: 0.2
    tier: frontier
"""


@pytest.fixture()
def registry_path(tmp_path, monkeypatch):
    p = tmp_path / "upgrade_models.yaml"
    p.write_text(REGISTRY_YAML, encoding="utf-8")
    for key in (
        "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1", "TESTKEY_FRONTIER_1",
    ):
        monkeypatch.delenv(key, raising=False)
    return p


def _set_keys(monkeypatch, *names):
    for n in names:
        monkeypatch.setenv(n, "x")


def test_tier_members_defined_tiers():
    assert tier_members(1) == {"proposers": ["economy"], "judges": ["mid"]}
    # Tier 2 judges = frontier, not mid (2026-08-16 deviation from the
    # plan's original D4 table — see jarvis/council/config.py comment):
    # mid appeared in both tier-2 pools, violating D5's disjointness rule.
    assert tier_members(2) == {"proposers": ["frontier", "mid"], "judges": ["frontier"]}


def test_tier_members_raises_on_undefined_tier():
    with pytest.raises(KeyError):
        tier_members(3)


def test_resolve_members_tier1_proposers_are_economy(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1")
    names = resolve_members(1, "proposers", registry_path=registry_path)
    assert set(names) == {"k-economy-1", "k-economy-2"}


def test_resolve_members_tier1_judges_are_mid(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1")
    names = resolve_members(1, "judges", registry_path=registry_path)
    assert names == ["k-mid-1"]


def test_resolve_members_tier2_partitions_a_single_frontier_to_judging(
        registry_path, monkeypatch):
    """Larry 2026-08-19 (option b). Was: proposers == {frontier, mid}, which
    is exactly what left the judge pool empty — proposers took the whole
    frontier tier and `exclude` then removed every one of them from judging.

    TIER_PARTITION now splits frontier between the roles before either
    resolves. This fixture has ONE frontier profile, so the split is
    degenerate and it is reserved for JUDGING: a round with no judges cannot
    happen at all, while a round proposing only from mid merely has less to
    choose from. The degenerate case is a deliberate outcome, not an
    accident — see _partition_judges."""
    _set_keys(monkeypatch, "TESTKEY_MID_1", "TESTKEY_FRONTIER_1")
    names = resolve_members(2, "proposers", registry_path=registry_path)
    assert set(names) == {"k-mid-1"}


def test_resolve_members_tier2_judges_are_frontier(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_MID_1", "TESTKEY_FRONTIER_1")
    names = resolve_members(2, "judges", registry_path=registry_path)
    assert names == ["k-frontier-1"]


def test_resolve_members_tier2_convenes_with_disjoint_roles(
        registry_path, monkeypatch):
    """Replaces a test that asserted NoUsableProfilesError here and called it
    correct. It was correct only in the sense of being what the code did:
    every tier-2 escalation hit it, convene() turned it into
    _finalize_too_small, and a second escalation therefore declined to
    convene the council that tier exists for — silently, in the one path
    that only fires after two validation failures and a failed repair.

    The property worth pinning is not "raises" but the pair: BOTH roles
    resolve, and no model does both jobs in one round."""
    _set_keys(monkeypatch, "TESTKEY_MID_1", "TESTKEY_FRONTIER_1")
    proposer_names = resolve_members(2, "proposers", registry_path=registry_path)
    judge_names = resolve_members(
        2, "judges", registry_path=registry_path, exclude=set(proposer_names),
    )
    assert proposer_names, "tier 2 must resolve proposers"
    assert judge_names, "tier 2 must resolve judges — this is the bug that was"
    assert not set(proposer_names) & set(judge_names)


def test_resolve_members_still_raises_when_a_role_is_truly_empty(
        registry_path, monkeypatch):
    """The partition must not paper over a genuinely unusable council. With
    no frontier key at all, tier-2 judges have nothing to reserve and the
    loud failure is still correct (council.py treats it as a convene()
    failure, D13) — never a silent empty judge pool."""
    _set_keys(monkeypatch, "TESTKEY_MID_1")
    with pytest.raises(NoUsableProfilesError):
        resolve_members(2, "judges", registry_path=registry_path)


def test_resolve_members_missing_key_excluded(registry_path, monkeypatch):
    # Only one economy key present -> the other economy profile is dropped,
    # never silently kept.
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_MID_1")
    names = resolve_members(1, "proposers", registry_path=registry_path)
    assert names == ["k-economy-1"]


def test_resolve_members_degenerate_tier_falls_back_up(registry_path, monkeypatch):
    # No economy keys at all -> tier 1 proposers falls back to mid.
    _set_keys(monkeypatch, "TESTKEY_MID_1")
    names = resolve_members(1, "proposers", registry_path=registry_path)
    assert names == ["k-mid-1"]


def test_resolve_members_no_usable_profile_raises(registry_path, monkeypatch):
    # No keys present anywhere -> nothing usable at any tier.
    with pytest.raises(NoUsableProfilesError):
        resolve_members(1, "proposers", registry_path=registry_path)


def test_resolve_members_ui_selection_narrows(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1")
    names = resolve_members(
        1, "proposers", registry_path=registry_path,
        selected={"economy": ["k-economy-2"]},
    )
    assert names == ["k-economy-2"]


def test_resolve_members_empty_ui_selection_falls_back_to_full_tier(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1")
    names = resolve_members(
        1, "proposers", registry_path=registry_path,
        selected={"economy": []},
    )
    assert set(names) == {"k-economy-1", "k-economy-2"}


# --------------------------------------------------- V8: judge backfill

TWO_MID_REGISTRY_YAML = REGISTRY_YAML + """  - name: k-mid-2
    label: mid two
    provider: fixture_gateway
    model: mid-model-2
    identity: fixture_gateway/mid-model-2
    base_url: https://fixture.invalid/v1
    api_key_env: TESTKEY_MID_2
    temperature: 0.2
    tier: mid
"""


@pytest.fixture()
def two_mid_registry_path(tmp_path, monkeypatch):
    p = tmp_path / "upgrade_models_two_mid.yaml"
    p.write_text(TWO_MID_REGISTRY_YAML, encoding="utf-8")
    for key in (
        "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1", "TESTKEY_MID_2",
        "TESTKEY_FRONTIER_1",
    ):
        monkeypatch.delenv(key, raising=False)
    return p


def test_v8_backfill_fires_when_mid_yields_one_judge(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1",
              "TESTKEY_FRONTIER_1")
    names = resolve_members(1, "judges", registry_path=registry_path)
    assert names == ["k-mid-1", "k-frontier-1"]  # mid first, backfill after


def test_v8_no_backfill_when_mid_alone_meets_target(
    two_mid_registry_path, monkeypatch,
):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1",
              "TESTKEY_MID_2", "TESTKEY_FRONTIER_1")
    names = resolve_members(1, "judges", registry_path=two_mid_registry_path)
    assert set(names) == {"k-mid-1", "k-mid-2"}
    assert "k-frontier-1" not in names  # frontier never consulted — target already met


def test_v8_backfill_candidate_in_exclude_is_skipped(registry_path, monkeypatch):
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1",
              "TESTKEY_FRONTIER_1")
    names = resolve_members(
        1, "judges", registry_path=registry_path, exclude={"k-frontier-1"},
    )
    assert names == ["k-mid-1"]  # backfill candidate excluded, target not reached


def test_v8_backfill_exhausted_below_target_still_convenes(registry_path, monkeypatch):
    # No frontier key present -> backfill finds nothing, but the round is
    # not blocked: the hard floor (COUNCIL_MIN_JUDGES) is 1, well below
    # COUNCIL_JUDGE_TARGET's 2.
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_ECON_2", "TESTKEY_MID_1")
    names = resolve_members(1, "judges", registry_path=registry_path)
    assert names == ["k-mid-1"]


def test_v8_proposer_resolution_untouched_by_backfill(registry_path, monkeypatch):
    # Proposers never backfill even if the pool is thin.
    _set_keys(monkeypatch, "TESTKEY_ECON_1", "TESTKEY_MID_1", "TESTKEY_FRONTIER_1")
    names = resolve_members(1, "proposers", registry_path=registry_path)
    assert names == ["k-economy-1"]  # not topped up from mid/frontier


def test_should_shadow_deterministic_same_round_id():
    r = "some-round-id-123"
    assert should_shadow(r, 1) == should_shadow(r, 1)


def test_should_shadow_never_for_undefined_tier():
    assert should_shadow("any-round", 2) is False  # tier 2 absent from COUNCIL_SHADOW_TIERS


def test_should_shadow_rate_zero_never_shadows(monkeypatch):
    import jarvis.council.config as cfg
    monkeypatch.setattr(cfg, "COUNCIL_SHADOW_RATE", 0.0)
    for i in range(20):
        assert cfg.should_shadow(f"round-{i}", 1) is False


def test_should_shadow_rate_one_always_shadows(monkeypatch):
    import jarvis.council.config as cfg
    monkeypatch.setattr(cfg, "COUNCIL_SHADOW_RATE", 1.0)
    for i in range(20):
        assert cfg.should_shadow(f"round-{i}", 1) is True
