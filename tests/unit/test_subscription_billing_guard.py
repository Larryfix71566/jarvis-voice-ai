"""Offline refusal checks. All credentials and transports are synthetic."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jarvis import llm_client, model_routing as routing
from jarvis.model_execution import execute_chat
from jarvis.provider_access import ProviderAccessError

URL = "https://openrouter.ai/api/v1"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "legacy")
    monkeypatch.setenv("JARVIS_MODEL_PREFERENCES_ENABLED", "0")


@pytest.mark.parametrize("route", ["saygm", "direct_api"])
def test_legacy_rejects_paid_fallback(route):
    config = routing.load_access_config()
    config["workloads"]["planning"]["fallback_routes"] = [route]
    with pytest.raises(routing.ModelRouteError, match="fallback"):
        routing.resolve_policy("planning", access_config=config)


@pytest.mark.parametrize("vendor", [" KIMI ", "moonshotai", "claude", "codex", "openai "])
@pytest.mark.parametrize("field", ["model", "provider"])
def test_vendor_aliases_rejected_before_construction(monkeypatch, vendor, field):
    constructor = Mock(side_effect=AssertionError("unexpected SDK construction"))
    monkeypatch.setattr(llm_client.openai, "OpenAI", constructor)
    value = vendor + "/example" if field == "model" else vendor
    with pytest.raises(ProviderAccessError, match="retired"):
        llm_client.make_sync_client(api_key="fixture", base_url=URL, **{field: value})
    constructor.assert_not_called()


@pytest.mark.parametrize("extra", [
    {"model": "anthropic/other"}, {"models": ["openai/o3"]},
    {"preset": "dynamic"}, {"route": "fallback"}, {"provider": {"allow_fallbacks": True}},
])
def test_extra_body_cannot_override_checked_destination(monkeypatch, extra):
    create = Mock(side_effect=AssertionError("unexpected transport"))
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm_client.openai, "OpenAI", lambda **_: sdk)
    client = llm_client.make_sync_client(api_key="fixture", base_url=URL)
    with pytest.raises(ProviderAccessError):
        client.chat.completions.create(model="x-ai/fixture", messages=[], extra_body=extra)
    create.assert_not_called()


def test_legacy_redirect_disabled_and_rechecked():
    client = llm_client.make_sync_client(api_key="fixture", base_url=URL)
    try:
        assert not client._client.follow_redirects
        client._client.follow_redirects = True
        with pytest.raises(ProviderAccessError, match="redirect"):
            llm_client._require_safe_api_transport(client)
    finally:
        client.close()


def paid():
    return routing.resolve_model_route(
        "developer", explicit_profile="or-grok-4.6", explicit_route="direct_api",
        environ={"OPENROUTER_API_KEY": "synthetic"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", [
    {"model": "openai/retired"}, {"identity": "anthropic/retired"},
    {"provider": "moonshot"}, {"base_url": "https://api.deepseek.com/v1"},
])
async def test_injected_transport_rechecked_before_admission(changes):
    factory = Mock(side_effect=AssertionError("unexpected injected client"))
    with pytest.raises(ProviderAccessError, match="retired"):
        await execute_chat(None, replace(paid(), **changes), client_factory=factory)
    factory.assert_not_called()


def test_resolved_profile_is_refused_before_api_key_lookup(monkeypatch):
    profile = dict(routing._load_model_registry()["profiles"]["or-grok-4.6"])
    profile.update(identity="moonshotai/test", model="alias")
    route = routing._route_for_profile(profile, "direct_api")
    policy = routing.resolve_policy("developer", explicit_profile="or-grok-4.6",
                                    explicit_route="direct_api")
    with pytest.raises(routing.ModelRouteError, match="retired"):
        routing._resolved_route(policy, profile, route, {})


@pytest.mark.parametrize("profile", ["claude-sonnet-5", "claude-opus", "codex-subscription"])
def test_retired_gateway_model_refused_before_catalog_and_key(monkeypatch, profile):
    fetch = Mock(side_effect=AssertionError("unexpected catalog request"))
    monkeypatch.setattr("jarvis.saygm.fetch_catalog", fetch)
    with pytest.raises(routing.ModelRouteError, match="retired"):
        routing.resolve_model_route_checked("memory", explicit_route="saygm",
                                            explicit_profile=profile, environ={})
    fetch.assert_not_called()


@pytest.mark.parametrize("mode", ["legacy", "direct_apis_disabled", "subscription_only"])
@pytest.mark.parametrize("model", ["claude-sonnet-5-TEE", "gpt-5", "o3-mini", "deepseek-v3", "kimi-k2"])
def test_no_bare_vendor_models_on_gateways(monkeypatch, mode, model):
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", mode)
    ctor = Mock(side_effect=AssertionError("unexpected constructor"))
    monkeypatch.setattr(llm_client.openai, "AsyncOpenAI", ctor)
    with pytest.raises(ProviderAccessError):
        llm_client.make_async_client(api_key="fixture", base_url=URL, model=model)
    ctor.assert_not_called()


@pytest.mark.asyncio
async def test_catalog_cannot_route_unrelated_slug_to_retired_upstream():
    selected = paid()
    rewritten = replace(selected, route=replace(selected.route, upstream_provider="anthropic"))
    with pytest.raises(ProviderAccessError, match="retired"):
        await execute_chat(None, rewritten, client_factory=Mock(side_effect=AssertionError))


@pytest.mark.parametrize("model", [
    "openrouter/auto", "openrouter/free", "@saved", "openrouter/auto:online",
    "auto:online", "x-ai/grok-4.6@preset/saved",
])
def test_automatic_gateway_selection_refused(model):
    with pytest.raises(ProviderAccessError):
        llm_client.make_sync_client(api_key="fixture", base_url=URL, model=model)


@pytest.mark.parametrize("mode", [None, "legacy", "direct_apis_disabled", "subscription_only"])
def test_voice_and_anonymous_api_are_not_an_escape_hatch(monkeypatch, mode):
    from jarvis.provider_access import require_api_access, require_voice_readiness
    if mode is None:
        monkeypatch.delenv("JARVIS_LLM_ACCESS_MODE")
    else:
        monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", mode)
    with pytest.raises(ProviderAccessError):
        require_api_access()
    for url, model in [
        ("https://API.ANTHROPIC.COM./v1", "alias"),
        ("https://api.openai.com/v1", "alias"),
        ("https://api.moonshot.cn/v1", "alias"),
        ("https://api.deepseek.com", "alias"),
        (URL, "moonshotai/kimi-k3"), (URL, "OpenAI/gpt-5-mini"),
        (URL, "anthropic/claude-opus-5"), (URL, "deepseek/deepseek-v4-pro"),
    ]:
        with pytest.raises(ProviderAccessError):
            require_voice_readiness(base_url=url, model=model)


@pytest.mark.parametrize("mode", [None, "legacy", "direct_apis_disabled", "subscription_only"])
def test_every_default_uses_subscription_without_expanding_privacy_or_capabilities(monkeypatch, mode):
    if mode is None:
        monkeypatch.delenv("JARVIS_LLM_ACCESS_MODE")
    else:
        monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", mode)
    config = routing.load_access_config()
    assert config["defaults"]["route"] == "subscription"
    for workload in config["workloads"]:
        monkeypatch.delenv("JARVIS_MODEL_ROUTE_" + workload.upper(), raising=False)
        monkeypatch.delenv("JARVIS_MODEL_PROFILE_" + workload.upper(), raising=False)
        policy = routing.resolve_policy(workload)
        assert policy.route == "subscription" and not policy.fallback_routes
        if policy.privacy != "approved_external" or "images" in policy.required_capabilities:
            with pytest.raises(routing.ModelRouteError, match="requires|lacks"):
                routing.resolve_model_route(workload, environ={})
            continue
        selected = routing.resolve_model_route(workload, environ={})
        assert selected.route.billing == "subscription" and selected.api_key_env is None
        assert selected.route.capabilities == policy.required_capabilities


def test_cached_gateway_selector_is_checked_before_dispatch():
    from jarvis.privacy_policy import DataPolicy
    from jarvis.provider_access import validated_api_request
    route = paid()
    for override in ({"models": ["openai/o3"]}, {"extra_body": {"model": "anthropic/example"}}):
        with pytest.raises(ProviderAccessError, match="override"):
            with validated_api_request(route, DataPolicy("approved_external"),
                                       {"model": route.model, "messages": [], **override}):
                pytest.fail("Unverified routing reached dispatch")


def test_example_configuration_keeps_subscription_defaults():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / ".env.example").read_text()
    env = dict(line.split("=", 1) for line in text.splitlines()
               if "=" in line and not line.lstrip().startswith("#"))
    for workload in ("VOICE_SUPERVISOR", "MEMORY", "BACKGROUND"):
        assert env["JARVIS_MODEL_ROUTE_" + workload] == "subscription"
    for field in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL"):
        assert not env.get(field)
