from unittest.mock import AsyncMock, Mock

import pytest

from jarvis.bot import personality_trial as trial, pipeline, subscription_llm
from jarvis.bot.personality_trial import PersonalityTrial
from jarvis.model_routing import ModelRouteError
from jarvis.privacy_policy import DataPolicy
from jarvis.voice_sources import VoiceSources
from tests.integration import test_bot_wiring as wiring
from tests.unit.test_subscription_voice import Native

runtime = wiring.runtime
fakes = wiring.fakes


@pytest.fixture
def isolated(tmp_path, monkeypatch, fresh_db):
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "1")
    monkeypatch.setenv("JARVIS_TOOL_MENU_DIR", str(tmp_path / "menus"))
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.delenv("JARVIS_VOICE_STREAMING_ENABLED", raising=False)
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TOOLS_ENABLED", "1")
    native = Native()
    monkeypatch.setattr(subscription_llm, "make_route_client", lambda _: native)
    return tmp_path, native


def candidate(path, scenario="greeting"):
    return PersonalityTrial(scenario, "playful", path, "claude-sonnet-5-5")


async def test_startup_only_sends_fixture_content_and_leaves_normal_stores_alone(isolated, monkeypatch):
    path, native = isolated
    forbidden = Mock(side_effect=AssertionError("normal startup dependency reached"))
    monkeypatch.setattr("jarvis.memory.render_memory_context", forbidden)
    for name in ("load_sub_agents", "load_settings", "run_migrations",
                 "setup_logging", "build_remember_tool", "build_pipeline"):
        monkeypatch.setattr(pipeline, name, forbidden)
    monkeypatch.setattr(pipeline.notices, "take_pending", forbidden)
    from jarvis.db import get_conn
    from contextlib import closing
    # Deliberately seed the surrounding normal test store, outside trial storage.
    with closing(get_conn()) as db, db:
        from jarvis.memory import upsert_fact
        upsert_fact(db, "user.rehearsal", "PRIVATE_NORMAL_SESSION_CANARY", None)
        assert db.execute("SELECT content FROM memories WHERE key = ?", ("user.rehearsal",)).fetchone()[0] == "PRIVATE_NORMAL_SESSION_CANARY"
        before = list(db.iterdump())
    t = candidate(path)
    await pipeline.run_session(None, personality_trial=t)
    forbidden.assert_not_called()
    assert t.replies == ["Synthetic clock says noon."]
    assert len(native.requests) == 1
    request, args = native.requests[0]
    assert request.data_policy.level == "approved_external"
    assert [tool.name for tool in request.tools] == ["trial_noop"]
    assert "PRIVATE_NORMAL_SESSION_CANARY" not in repr(args)
    assert [m["role"] for m in args["messages"]] == ["system", "user"]
    assert args["messages"][-1]["content"] == "Good morning, Mortimer."
    with closing(get_conn()) as db:
        assert before == list(db.iterdump())
    with pytest.raises(ValueError, match="new personality trial"):
        await pipeline.run_session(None, personality_trial=t)


async def test_multi_turn_uses_only_this_sessions_replies(isolated):
    path, native = isolated
    t = candidate(path, "tone-switch")
    await pipeline.run_session(None, personality_trial=t)
    assert len(t.replies) == len(native.requests) == 3
    assert [m["role"] for m in native.requests[-1][1]["messages"]] == [
        "system", "user", "assistant", "user", "assistant", "user"]
    await pipeline.run_session(None, personality_trial=candidate(path))
    assert len(native.requests[-1][1]["messages"]) == 2


@pytest.mark.parametrize("level", ["confidential", "local_only", None])
async def test_protected_or_unclassified_trial_history_refused_before_client(isolated, monkeypatch, level):
    path, native = isolated
    original = VoiceSources.bind

    def bind(sources, message, policy):
        if message["role"] == "user":
            if level is None:
                return
            policy = DataPolicy(level, "test-source")
        original(sources, message, policy)
    monkeypatch.setattr(VoiceSources, "bind", bind)
    with pytest.raises(RuntimeError, match="tool-free answer"):
        await pipeline.run_session(None, personality_trial=candidate(path))
    assert not native.requests


async def test_trial_cannot_be_selected_by_transport_and_normal_startup_still_refuses(
        runtime, fakes, isolated, monkeypatch):
    path, native = isolated
    with pytest.raises(ValueError, match="isolated launcher"):
        await pipeline.run_session(wiring.FakeTransport(), personality_trial=candidate(path))
    await pipeline.run_session(None, personality_trial=candidate(path))
    _, _, aggregators, _ = pipeline.build_pipeline(wiring.FakeTransport(), runtime)
    context = aggregators.user().context
    assert runtime.voice_sources.policy_for_context(context).level == "approved_external"
    # A normal injected turn still has no trial grant.
    runtime.voice_sources.append(aggregators.user(), "Private normal-session information")
    assert runtime.voice_sources.policy_for_context(context).level == "confidential"
    from jarvis.model_routing import resolve_model_route
    from jarvis.privacy_policy import assert_route_allowed
    with pytest.raises(ModelRouteError, match="confidential"):
        assert_route_allowed(resolve_model_route("voice_supervisor").route,
                             runtime.voice_sources.policy_for_context(context))
    assert "Inert rehearsal" not in str(context.tools)
    assert len(native.requests) == 1


async def test_unregistered_tool_cannot_dispatch(isolated):
    path, native = isolated
    native.tool = True  # Requests fixture_clock, absent from the trial menu.
    with pytest.raises(RuntimeError, match="tool-free answer"):
        await pipeline.run_session(None, personality_trial=candidate(path))
    assert len(native.requests) == 1
    params = Mock(result_callback=AsyncMock())
    await trial._refuse_tool(params)
    params.result_callback.assert_awaited_once_with({"status": "unavailable"})


async def test_only_exact_receipt_can_launch_native_client(isolated, monkeypatch):
    path, _ = isolated
    from jarvis import subscription_tools
    # Restore the factory to exercise the actual provider receipt check.
    from jarvis.model_routing import make_route_client
    monkeypatch.setattr(subscription_llm, "make_route_client", make_route_client)
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TOOLS_ENABLED", "1")
    receipts = path / "wrong-receipts"
    receipts.mkdir()
    (receipts / "normal.json").write_text('{"tool_names":["remember"]}')
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT", str(receipts))
    monkeypatch.setattr(subscription_tools, "claude_tool_runtime_identity",
                        lambda: {"path": "/synthetic", "version": "fixture", "sha256": "fixture"})
    start = AsyncMock(side_effect=AssertionError("unqualified provider launch"))
    monkeypatch.setattr("asyncio.create_subprocess_exec", start)
    with pytest.raises(RuntimeError, match="tool-free answer"):
        await pipeline.run_session(None, personality_trial=candidate(path))
    start.assert_not_awaited()


def test_route_selection_copy_reads_only_voice_workload(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from scripts.run_personality_trial import copy_voice_preference
    source = tmp_path / "normal.db"
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("CREATE TABLE model_route_preferences(workload,profile,route,privacy)")
        db.executemany("INSERT INTO model_route_preferences VALUES (?,?,?,?)", [
            ("voice_supervisor", "chosen", "subscription", "approved_external"),
            ("council", "UNRELATED_CANARY", "subscription", "local_only")])
    before = source.read_bytes()
    target = tmp_path / "fresh.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(target))
    monkeypatch.delenv("JARVIS_MODEL_PREFERENCES_ENABLED", raising=False)
    copy_voice_preference(source)
    assert source.read_bytes() == before
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("SELECT workload,profile,route,privacy FROM model_route_preferences").fetchall() == [
            ("voice_supervisor", "chosen", "subscription", "approved_external")]


async def test_disabled_native_route_cannot_qualify_or_send(isolated, monkeypatch):
    path, native = isolated
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TOOLS_ENABLED", "0")
    for menu_only in (True, False):
        t = candidate(path)
        t.menu_only = menu_only
        with pytest.raises(ValueError, match="configured native subscription"):
            await pipeline.run_session(None, personality_trial=t)
    assert not native.requests
    assert not (path / "menus").exists()


async def test_guarded_partial_answer_cannot_count_as_completed(isolated, monkeypatch):
    path, native = isolated
    monkeypatch.setenv("JARVIS_REPLY_GUARD_MODE", "correct")
    execute = native.execute_request

    async def guarded_response(request, resolved, args):
        response = await execute(request, resolved, args)
        response.choices[0].message.content = "Radar is loading. I don't have a tool to pull live radar."
        return response

    monkeypatch.setattr(native, "execute_request", guarded_response)
    t = candidate(path)
    with pytest.raises(RuntimeError, match="complete tool-free answer"):
        await pipeline.run_session(None, personality_trial=t)
    assert not t.replies
    assert len(native.requests) == 1
