"""Safety and lifecycle checks for the direct subscription supervisor."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jarvis.agents import supervisor
from jarvis.bot.sensitive_turn import SensitiveTurn, current_sensitive_turn
from jarvis.model_execution import ModelExecutionResult, ModelToolCall
from jarvis.model_routing import ModelRouteError
from jarvis.privacy_policy import DataPolicy
from jarvis.provider_access import ProviderAccessError

PUBLIC = DataPolicy("approved_external", "synthetic-fixture")


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_MODEL_PREFERENCES_ENABLED", "0")
    monkeypatch.setattr(
        supervisor, "render_memory_context", lambda: pytest.fail("read persistent memory")
    )
    monkeypatch.setattr(supervisor.Orchestrator, "_persist", lambda *_: None)
    monkeypatch.setattr(supervisor, "record_tool_menu", Mock())
    monkeypatch.setattr(supervisor, "record_execution_result", Mock())
    registry = Mock()
    registry.openai_tools.return_value = [
        {
            "type": "function",
            "function": {"name": "get_current_time", "parameters": {"type": "object", "properties": {}}},
        }
    ]
    registry.call_for_subscription = AsyncMock(return_value=('{"time":"noon"}', PUBLIC))
    client = SimpleNamespace(close_request=AsyncMock())
    monkeypatch.setattr(supervisor, "make_route_client", Mock(return_value=client))
    token = current_sensitive_turn.set(SensitiveTurn())
    try:
        yield registry, client
    finally:
        current_sensitive_turn.reset(token)


def make(registry, **changes):
    settings = SimpleNamespace(
        jarvis_name="Assistant",
        jarvis_user_name="Test",
        jarvis_timezone="UTC",
        jarvis_units="metric",
        jarvis_llm_access_mode="subscription_only",
    )
    options = {"mode": "direct", "allowed_servers": ["mcp-time"], "subscription_policy": PUBLIC}
    return supervisor.Orchestrator(settings, registry, "test", **{**options, **changes})


@pytest.mark.parametrize(
    "change",
    [
        {"subscription_policy": DataPolicy()},
        {"subscription_policy": DataPolicy("local_only", "secret")},
        {"mode": "delegating"},
        {"allowed_servers": []},
        {"voice": True},
        {"temperature": 0.1},
        {"client_factory": lambda _: pytest.fail("paid client constructed")},
    ],
)
def test_only_explicit_public_direct_sessions_are_eligible(isolated, change):
    with pytest.raises(ModelRouteError):
        make(isolated[0], **change)
    supervisor.make_route_client.assert_not_called()


def test_no_implicit_client_when_session_not_approved(isolated):
    with pytest.raises(ProviderAccessError):
        make(isolated[0], subscription_policy=None)


@pytest.mark.parametrize("field,value", [("route", "direct_api"), ("fallback_routes", ("direct_api",))])
async def test_paid_or_fallback_policy_stops_before_resolution(isolated, monkeypatch, field, value):
    policy = supervisor.resolve_policy("voice_supervisor")
    monkeypatch.setattr(supervisor, "resolve_policy", lambda _: replace(policy, **{field: value}))
    monkeypatch.setattr(
        supervisor, "resolve_model_route", lambda _: pytest.fail("resolved a paid route")
    )
    with pytest.raises(ModelRouteError):
        await make(isolated[0]).chat("What time is it?")
    supervisor.make_route_client.assert_not_called()


async def test_sensitive_text_never_reaches_history_or_client(isolated):
    orch = make(isolated[0])
    current_sensitive_turn.get().arm("protected")
    with pytest.raises(ModelRouteError):
        await orch.chat("synthetic private marker")
    assert not orch.history
    supervisor.make_route_client.assert_not_called()


def result(request, *, call=False):
    calls = (ModelToolCall("clock", "get_current_time", {}),) if call else ()
    return ModelExecutionResult(
        request.task_id,
        request.parent_request_id,
        "test",
        "subscription",
        "subscription",
        "subscription",
        "" if call else "noon",
        PUBLIC,
        tool_calls=calls,
    )


async def test_rounds_share_native_parent_and_do_not_replay_tools(isolated, monkeypatch):
    registry, client = isolated
    requests = []

    async def run(request, resolved, *, client_factory):
        assert client_factory(resolved) is client
        assert resolved.route.billing == "subscription"
        assert request.data_policy == PUBLIC
        assert [t.name for t in request.tools] == ["get_current_time"]
        requests.append(request)
        return result(request, call=len(requests) == 1)

    monkeypatch.setattr(supervisor, "execute_chat", run)
    orch = make(registry)
    assert await orch.chat("What time is it?") == "noon"
    assert await orch.chat("Say that again") == "noon"
    first, second, third = requests
    assert first.parent_request_id == second.parent_request_id != third.parent_request_id
    assert first.task_id != second.task_id
    assert second.context[-1].tool_call_id == "clock"
    assert all(m.role != "tool" and not m.tool_calls for m in third.context)
    registry.call_for_subscription.assert_awaited_once_with("get_current_time", {}, ["mcp-time"])
    assert client.close_request.await_count == 2
    assert supervisor.record_execution_result.call_count == 3


@pytest.mark.parametrize("error", [asyncio.CancelledError, ProviderAccessError])
async def test_no_retry_or_fallback_on_failure(isolated, monkeypatch, error):
    registry, client = isolated
    execute = AsyncMock(side_effect=error)
    monkeypatch.setattr(supervisor, "execute_chat", execute)
    with pytest.raises(error):
        await make(registry).chat("time")
    execute.assert_awaited_once()
    registry.call_for_subscription.assert_not_awaited()
    client.close_request.assert_awaited_once()


async def test_protected_tool_output_stops_before_another_completion(isolated, monkeypatch):
    registry, client = isolated

    async def protected(*args):
        current_sensitive_turn.get().arm("protected")
        return "secret marker", PUBLIC

    registry.call_for_subscription.side_effect = protected

    async def run(request, *args, **kwargs):
        return result(request, call=True)

    execute = AsyncMock(side_effect=run)
    monkeypatch.setattr(supervisor, "execute_chat", execute)
    orch = make(registry)
    with pytest.raises(ModelRouteError):
        await orch.chat("time")
    execute.assert_awaited_once()
    assert "secret marker" not in str(orch.history)
    client.close_request.assert_awaited_once()


def test_unclassified_registry_cannot_opt_in(isolated):
    registry, _ = isolated
    registry.call_for_subscription = None
    with pytest.raises(ModelRouteError):
        make(registry)


@pytest.mark.parametrize("label", [None, DataPolicy(), DataPolicy("local_only", "protected")])
async def test_public_prompt_does_not_authorize_protected_tool_results(isolated, monkeypatch, label):
    registry, client = isolated
    registry.call_for_subscription.return_value = ("private", label)

    async def run(request, *args, **kwargs):
        return result(request, call=True)

    execute = AsyncMock(side_effect=run)
    monkeypatch.setattr(supervisor, "execute_chat", execute)
    orch = make(registry)
    with pytest.raises(ModelRouteError):
        await orch.chat("time")
    execute.assert_awaited_once()
    assert "private" not in str(orch.history)
    client.close_request.assert_awaited_once()
