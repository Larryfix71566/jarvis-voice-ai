"""The council seats subscription models (Larry 2026-11-30).

"no api for platforms where we already have a subscription established" and
"establish the use of our subscriptions for the council as well". Before this
the council admitted only profiles with an API key, so the Claude and Codex
subscription profiles (which carry none) were never seated, and the OpenRouter
profiles that were seated were refused by the workload's subscription route.
These tests use the real split registry and access config; nothing contacts a
provider and no credential value is read beyond a synthetic placeholder.
"""
from types import SimpleNamespace

import pytest

from jarvis import model_routing as routing
from jarvis.agents.upgrade_agent import available_models, load_model_registry
from jarvis.council import config as council_config
from jarvis.council import council


@pytest.fixture
def routed(monkeypatch):
    monkeypatch.delenv("JARVIS_UPGRADE_MODELS", raising=False)
    monkeypatch.delenv("JARVIS_LLM_ACCESS_MODE", raising=False)
    monkeypatch.delenv("JARVIS_MODEL_ROUTE_COUNCIL", raising=False)
    monkeypatch.delenv("JARVIS_MODEL_ROUTE_PLANNING", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_CODEX_SUBSCRIPTION_NO_TOOLS_VERIFIED", raising=False)
    monkeypatch.delenv("JARVIS_CODEX_SUBSCRIPTION_CAPABILITY_RECEIPT", raising=False)
    monkeypatch.delenv("JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED", raising=False)
    monkeypatch.delenv("JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT", raising=False)
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "1")
    monkeypatch.setenv("JARVIS_MODEL_PREFERENCES_ENABLED", "0")
    return monkeypatch


def _profile(name):
    return load_model_registry()["profiles"][name]


def _catalog():
    return routing.load_access_config().get("routes") or {}


def test_claude_profiles_prefer_the_subscription(routed):
    assert routing.preferred_member_route(_profile("claude-sonnet-5-5"), _catalog()) == "subscription"
    assert routing.member_route_for("council", "claude-sonnet-5-5") == "subscription"


def test_claude_profiles_have_no_route_when_subscription_text_is_off(routed):
    routed.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "0")
    # No paid fallback: a Claude profile carries no API key, so it is unseated.
    assert routing.preferred_member_route(_profile("claude-sonnet-5-5"), _catalog()) is None
    assert not routing.member_route_available("council", "claude-sonnet-5-5")


def test_codex_is_seated_only_when_its_existing_gates_are_set(routed):
    assert routing.member_route_for("planning", "codex-subscription") is None
    routed.setenv("JARVIS_CODEX_SUBSCRIPTION_NO_TOOLS_VERIFIED", "1")
    routed.setenv("JARVIS_CODEX_SUBSCRIPTION_CAPABILITY_RECEIPT", "/receipt-fixture.json")
    assert routing.member_route_for("planning", "codex-subscription") == "codex_subscription"


def test_openrouter_profiles_keep_their_api_endpoint(routed):
    assert routing.member_route_for("council", "or-gemini-flash") is None  # no key
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    assert routing.preferred_member_route(_profile("or-gemini-flash"), _catalog()) == "direct_api"
    assert routing.member_route_for("council", "or-gemini-flash") == "direct_api"


def test_subscription_only_mode_drops_api_members(routed):
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    routed.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    assert routing.member_route_for("council", "or-gemini-flash") is None
    assert routing.member_route_for("council", "claude-sonnet-5") == "subscription"


def test_quality_floor_still_applies(routed):
    # Planning requires frontier; a mid Claude profile is not a planning author.
    assert routing.member_route_for("planning", "claude-sonnet-5-5") is None
    assert routing.member_route_for("planning", "claude-opus-5-5") == "subscription"


def test_subscription_members_come_before_api_members(routed):
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    mid = [m for m in available_models() if m.get("tier") == "mid"]
    mid.sort(key=lambda m: not m["name"].startswith("or-"))  # API profile listed first
    names = council_config.eligible_members(mid, "council")
    assert names[-1] == "or-grok-4.3"
    assert set(names[:-1]) == {"claude-sonnet-5", "claude-sonnet-5-5"}


def test_legacy_path_still_uses_key_presence(monkeypatch):
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "0")
    profiles = [{"name": "a", "key_present": True}, {"name": "b", "key_present": False}]
    assert council_config.eligible_members(profiles, "council") == ["a"]


def test_tier_one_council_convenes_on_subscriptions_without_openrouter(routed):
    proposers = council_config.resolve_members(1, "proposers", seed="fixture")
    judges = council_config.resolve_members(1, "judges", seed="fixture", exclude=set(proposers))
    assert set(proposers) == {"claude-sonnet-5", "claude-sonnet-5-5"}
    assert len(judges) >= council_config.COUNCIL_MIN_JUDGES
    assert not set(proposers) & set(judges)
    assert all(routing.member_route_for("council", n) == "subscription" for n in proposers + judges)


def test_tier_one_backfills_a_thin_economy_tier_with_a_subscription_member(routed):
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    proposers = council_config.resolve_members(1, "proposers", seed="fixture")
    # The one economy profile alone was council_too_small; a subscription
    # member now makes up the minimum.
    assert len(proposers) == council_config.COUNCIL_MIN_PROPOSERS
    assert proposers[0] == "or-gemini-flash"
    assert routing.member_route_for("council", proposers[1]) == "subscription"


def test_tier_two_mixes_subscription_and_openrouter_members(routed):
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    proposers = council_config.resolve_members(2, "proposers", seed="fixture")
    judges = council_config.resolve_members(2, "judges", seed="fixture", exclude=set(proposers))
    seated = proposers + judges
    assert any(n.startswith("claude-") for n in seated)
    assert any(n.startswith("or-") for n in seated)
    assert not set(proposers) & set(judges)


async def test_member_route_asks_for_the_members_own_route(routed):
    calls = []

    def resolve(workload, **kwargs):
        calls.append((workload, kwargs))
        return SimpleNamespace(profile_name=kwargs["explicit_profile"])

    routed.setattr(council, "resolve_model_route_checked", resolve)
    routed.setenv("OPENROUTER_API_KEY", "SYNTHETIC_KEY_ONLY")
    await council._member_route({"name": "claude-sonnet-5"}, "council", None)
    await council._member_route({"name": "or-gemini-flash"}, "council", None)
    assert calls[0] == ("council", {"explicit_profile": "claude-sonnet-5",
                                    "explicit_route": "subscription"})
    assert calls[1][1]["explicit_route"] == "direct_api"


async def test_member_route_keeps_the_workload_route_for_an_unknown_profile(routed):
    calls = []
    routed.setattr(council, "resolve_model_route_checked",
                   lambda workload, **kwargs: calls.append(kwargs) or SimpleNamespace())
    await council._member_route({"name": "not-in-the-registry"}, "council", None)
    assert calls == [{"explicit_profile": "not-in-the-registry", "explicit_route": None}]
