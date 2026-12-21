"""Offline factory and dispatch checks for eligible APIs and retired providers."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import openai
import pytest

from jarvis import llm_client
from jarvis.provider_access import ProviderAccessError
from jarvis.usage_ledger import provider_from_base_url

GATEWAY = "https://openrouter.ai/api/v1"
MODES = (None, "legacy", "subscription_only", "direct_apis_disabled")


@pytest.fixture(autouse=True)
def _clean_native_env(monkeypatch):
    monkeypatch.delenv("JARVIS_ANTHROPIC_NATIVE", raising=False)
    monkeypatch.delenv("JARVIS_LLM_ACCESS_MODE", raising=False)


class TestNativeEnabled:
    def test_default_on(self):
        assert llm_client.native_enabled() is True

    def test_explicit_1_is_on(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ANTHROPIC_NATIVE", "1")
        assert llm_client.native_enabled() is True

    def test_explicit_0_is_off(self, monkeypatch):
        monkeypatch.setenv("JARVIS_ANTHROPIC_NATIVE", "0")
        assert llm_client.native_enabled() is False

    def test_read_fresh_not_cached(self, monkeypatch):
        assert llm_client.native_enabled() is True
        monkeypatch.setenv("JARVIS_ANTHROPIC_NATIVE", "0")
        assert llm_client.native_enabled() is False
        monkeypatch.delenv("JARVIS_ANTHROPIC_NATIVE")
        assert llm_client.native_enabled() is True


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("factory", [llm_client.make_sync_client, llm_client.make_async_client])
@pytest.mark.parametrize("provider,url", [
    (None, None),
    (None, "https://api.anthropic.com/v1/"),
    ("openrouter", "https://api.openai.com/v1"),
    (None, "https://api.moonshot.cn/v1"),
    ("openrouter", "https://api.moonshot.ai/v1"),
    (None, "https://api.deepseek.com/v1"),
    ("anthropic", GATEWAY),
    ("openai", GATEWAY),
    ("kimi", GATEWAY),
    ("deepseek", GATEWAY),
])
def test_retired_apis_refused_before_sdk(monkeypatch, mode, factory, provider, url):
    if mode is not None:
        monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", mode)
    ctor = Mock(side_effect=AssertionError("unexpected client construction"))
    monkeypatch.setattr(openai, "OpenAI", ctor)
    monkeypatch.setattr(openai, "AsyncOpenAI", ctor)
    for native in ("0", "1"):
        monkeypatch.setenv("JARVIS_ANTHROPIC_NATIVE", native)
        with pytest.raises(ProviderAccessError):
            factory(api_key="synthetic", provider=provider, base_url=url)
    ctor.assert_not_called()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("model", [
    "anthropic/claude-sonnet-5", "openai/gpt-5", "moonshotai/kimi-k3",
    "deepseek/deepseek-v3.2", "claude-sonnet-5", "gpt-5", "kimi-k3",
    "deepseek-v3.2", "openrouter/auto",
])
async def test_existing_gateway_clients_refuse_retired_models(monkeypatch, mode, model):
    sync_send = Mock(side_effect=AssertionError("unexpected sync transport"))
    async_send = AsyncMock(side_effect=AssertionError("unexpected async transport"))

    def sdk(send):
        return SimpleNamespace(base_url=GATEWAY, chat=SimpleNamespace(
            completions=SimpleNamespace(create=send)))

    monkeypatch.setattr(openai, "OpenAI", lambda **_: sdk(sync_send))
    monkeypatch.setattr(openai, "AsyncOpenAI", lambda **_: sdk(async_send))
    client = llm_client.make_sync_client(api_key="synthetic", base_url=GATEWAY)
    async_client = llm_client.make_async_client(api_key="synthetic", base_url=GATEWAY)
    if mode is not None:
        monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", mode)
    with pytest.raises(ProviderAccessError):
        client.chat.completions.create(model=model, messages=[])
    with pytest.raises(ProviderAccessError):
        await async_client.chat.completions.create(model=model, messages=[], stream=True)
    sync_send.assert_not_called()
    async_send.assert_not_called()


def test_permitted_gateway_preserves_sdk_settings_and_attribution():
    client = llm_client.make_sync_client(
        api_key="synthetic", base_url=GATEWAY, timeout=30.0, max_retries=0,
    )
    try:
        assert isinstance(client, openai.OpenAI)
        assert client.timeout == 30.0
        assert client.max_retries == 0
        assert provider_from_base_url(str(client.base_url)) == "openrouter"
    finally:
        client.close()


class TestOpenAIModuleAttributeLookup:
    """The one thing that MUST hold for tests/unit/test_upgrade_agent.py's
    existing `openai.OpenAI = FakeOpenAI` monkeypatch (no monkeypatch
    fixture, a raw module-attribute assignment with manual restore) to
    keep working after this module exists: llm_client.py must look up
    `openai.OpenAI`/`openai.AsyncOpenAI` at CALL time, never bind them at
    import time."""

    def test_sync_patch_on_openai_module_is_honored(self):
        constructed = {}

        class FakeOpenAI:
            def __init__(self, **kwargs):
                constructed.update(kwargs)
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=Mock()))

        original = openai.OpenAI
        openai.OpenAI = FakeOpenAI
        try:
            c = llm_client.make_sync_client(
                api_key="sk-test", base_url=GATEWAY,
                timeout=99.0, max_retries=0,
            )
        finally:
            openai.OpenAI = original
        assert isinstance(c, FakeOpenAI)
        assert constructed["api_key"] == "sk-test"
        assert constructed["timeout"] == 99.0
        assert constructed["max_retries"] == 0

    def test_async_patch_on_openai_module_is_honored(self):
        constructed = {}

        class FakeAsyncOpenAI:
            def __init__(self, **kwargs):
                constructed.update(kwargs)
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=Mock()))

        original = openai.AsyncOpenAI
        openai.AsyncOpenAI = FakeAsyncOpenAI
        try:
            c = llm_client.make_async_client(
                api_key="sk-test", base_url=GATEWAY,
            )
        finally:
            openai.AsyncOpenAI = original
        assert isinstance(c, FakeAsyncOpenAI)
        assert constructed["api_key"] == "sk-test"
