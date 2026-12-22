from types import SimpleNamespace

import pytest

import jarvis.memory_model as memory_model


class Settings:
    jarvis_memory_profile = "claude-sonnet-5"
    jarvis_background_profile = "claude-sonnet-5"
    openai_model = "supervisor-haiku"
    openai_api_key = "supervisor-key"
    openai_base_url = "https://supervisor.invalid/v1"


@pytest.fixture(params=["memory", "background"])
def legacy_factory(request, monkeypatch):
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "0")
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "legacy")
    return getattr(memory_model, f"make_{request.param}_async_client")


@pytest.mark.parametrize("key_present", [False, True])
def test_retired_profile_refused_before_key_lookup_or_client(legacy_factory, monkeypatch, key_present):
    class GuardedEnvironment(dict):
        def get(self, key, default=None):
            if key == "ANTHROPIC_API_KEY":
                pytest.fail("retired credential lookup")
            return super().get(key, default)

    env = GuardedEnvironment()
    if key_present:
        env["ANTHROPIC_API_KEY"] = "synthetic-unused"
    monkeypatch.setattr(memory_model, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(memory_model, "make_async_client",
                        lambda **kwargs: pytest.fail("retired API client constructed"))
    with pytest.raises(memory_model.MemoryModelUnavailable, match="retired"):
        legacy_factory(Settings())


@pytest.mark.parametrize("changed", [
    {"provider": "anthropic"}, {"base_url": "https://api.moonshot.ai/v1"},
    {"model": "openai/gpt-5.1"}, {"identity": "deepseek/alias"},
])
def test_gateway_cannot_hide_retired_vendor(legacy_factory, monkeypatch, changed):
    profile = dict(memory_model.load_model_registry()["profiles"]["or-grok-4.6"], **changed)
    monkeypatch.setattr(memory_model, "resolve_profile", lambda *_: profile)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-unused")
    monkeypatch.setattr(memory_model, "make_async_client",
                        lambda **kwargs: pytest.fail("retired API client constructed"))
    with pytest.raises(memory_model.MemoryModelUnavailable, match="retired"):
        legacy_factory(Settings())


class EligibleSettings(Settings):
    jarvis_memory_profile = "or-grok-4.6"
    jarvis_background_profile = "or-grok-4.6"


def test_legacy_factory_uses_only_its_own_model_and_credential(legacy_factory, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-key")
    monkeypatch.setenv("OPENAI_MODEL", "supervisor-haiku")
    seen = {}

    def fake_factory(**kwargs):
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(memory_model, "make_async_client", fake_factory)
    client, route = legacy_factory(EligibleSettings())
    assert client is not None
    assert route.profile == "or-grok-4.6"
    assert route.model == "x-ai/grok-4.6"
    assert route.provider == "openrouter"
    assert route.api_key_env == "OPENROUTER_API_KEY"
    assert route.model != Settings.openai_model
    assert route.base_url != Settings.openai_base_url
    assert seen == {
        "api_key": "synthetic-key",
        "base_url": "https://openrouter.ai/api/v1",
        "provider": "openrouter",
        "model": "x-ai/grok-4.6",
        "timeout": 60,
        "max_retries": 0,
    }


def test_missing_credential_never_uses_supervisor_key(legacy_factory, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(memory_model, "make_async_client",
                        lambda **kwargs: pytest.fail("client without approved credential"))
    with pytest.raises(memory_model.MemoryModelUnavailable, match="requires OPENROUTER_API_KEY"):
        legacy_factory(EligibleSettings())


@pytest.mark.parametrize("purpose", ["memory", "background"])
def test_enabled_source_floor_refuses_external_before_client_construction(monkeypatch, purpose):
    from jarvis.model_routing import AccessRoute, ResolvedModelRoute
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    external = ResolvedModelRoute(
        purpose, "fixture", "fixture", "openai", "https://fixture.invalid/v1",
        AccessRoute("direct_api", "openai_compatible", "provider_api", "OPENAI_API_KEY", "approved_external"),
        "OPENAI_API_KEY", "openai/fixture",
    )
    monkeypatch.setattr(memory_model, "resolve_model_route_checked", lambda *args, **kwargs: external)
    monkeypatch.setattr(memory_model, "make_route_client", lambda *args, **kwargs: pytest.fail("private source reached client"))
    factory = memory_model.make_memory_async_client if purpose == "memory" else memory_model.make_background_async_client
    with pytest.raises(memory_model.MemoryModelUnavailable, match="requires 'confidential'"):
        factory(Settings())


@pytest.mark.parametrize("purpose", ["memory", "background"])
def test_unexpected_enabled_route_failure_does_not_echo_provider_diagnostic(monkeypatch, purpose):
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    def fail(*args, **kwargs):
        raise RuntimeError("PRIVATE_ROUTE_DIAGNOSTIC_CANARY")
    monkeypatch.setattr(memory_model, "resolve_model_route_checked", fail)
    resolver = memory_model.resolve_memory_route if purpose == "memory" else memory_model.resolve_background_route
    with pytest.raises(memory_model.MemoryModelUnavailable) as caught:
        resolver(Settings())
    assert "error_type=RuntimeError" in str(caught.value)
    assert "PRIVATE_ROUTE_DIAGNOSTIC_CANARY" not in str(caught.value)
