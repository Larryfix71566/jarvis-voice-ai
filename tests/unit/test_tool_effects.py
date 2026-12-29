"""Every tool Mortimer has is listed in jarvis/tool_effects.py, by name."""
import asyncio
import importlib
from pathlib import Path

import pytest
import yaml

from jarvis import tool_effects as T
from jarvis.agents.delegate import build_delegate_tool
from jarvis.bot.model_route_tool import MODEL_ROUTE_TOOL_SCHEMA
from jarvis.bot.tool_schemas import supervisor_tool_schemas
from tests.unit.test_orchestrator import FakeSubAgent

ROOT = Path(__file__).resolve().parents[2]


def specialist_tools() -> list[str]:
    """The names each configured server really offers."""
    names = []
    for server in yaml.safe_load((ROOT / "config" / "mcp_servers.yaml").read_text())["servers"]:
        app = importlib.import_module(server["args"][1]).mcp
        offered = [tool.name for tool in asyncio.run(app.list_tools())]
        assert offered, server["name"]
        names += offered
    return names


def voice_tools() -> list[str]:
    schema, _ = build_delegate_tool({"librarian": FakeSubAgent("librarian")})
    schemas = supervisor_tool_schemas(
        schema, ui_control=True, screen=True, clipboard=True, command_console=True,
        shared_content=True, status=True, progress=True, follow_up=True, weather=True, brief=True)
    return [s["function"]["name"] for s in [*schemas, MODEL_ROUTE_TOOL_SCHEMA]] + ["hand_off"]


def test_every_tool_is_listed_once_and_nothing_else_is():
    specialists = specialist_tools()
    assert len(specialists) == len(set(specialists)), "two servers offer one name"
    assert set(specialists) | set(voice_tools()) == set(T.TOOL_EFFECTS) | T.DELEGATING_TOOLS
    assert not set(T.TOOL_EFFECTS) & T.DELEGATING_TOOLS


def test_no_tool_is_listed_under_two_effects():
    source = (ROOT / "jarvis" / "tool_effects.py").read_text()
    table = source[source.index("TOOL_EFFECTS"):source.index("# These run a specialist")]
    for name in T.TOOL_EFFECTS:
        assert table.count(f'"{name}"') == 1, name


@pytest.mark.parametrize("name", [
    "get_due_reminders", "read_clipboard", "show_commands", "set_reminder", "remember",
    "push", "app_build_submit", "selfedit_start", "selfedit_finish", "plan_start"])
def test_tools_that_change_something_are_not_repeatable(name):
    assert not T.may_repeat([name]) and not T.may_repeat(["web_search", name])


def test_repeatable_runs():
    assert T.may_repeat([])
    assert T.may_repeat(["web_search", "get_weather", "status_subscription"])


@pytest.mark.parametrize("name", ["", "a_new_tool", "WEB_SEARCH", "delegate_task", "hand_off"])
def test_an_unlisted_name_counts_as_a_change(name):
    assert T.tool_effect(name) == T.UNKNOWN and not T.may_repeat([name])


def test_reading_due_reminders_really_does_use_them_up(tmp_path, monkeypatch):
    """The reason it is not READ, checked against the real function."""
    from jarvis.db import get_conn, run_migrations
    from mcp_servers.mcp_reminders import logic

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "reminders.db"))
    run_migrations()
    with get_conn() as conn:
        conn.execute("INSERT INTO reminders (message, due_at, created_at) VALUES (?, ?, ?)",
                     ("water the plants", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"))
        conn.commit()
    assert len(logic.get_due_reminders()["reminders"]) == 1
    assert logic.get_due_reminders()["reminders"] == []
