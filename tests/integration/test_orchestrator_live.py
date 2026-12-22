"""Live subscription-only supervisor checks with a disposable MCP workspace.

Use RUN_LIVE=1 only after verifying subscription sign-in and disabling usage
credits. The normal native runtime, tool enablement and exact menu receipt
are required. No production vault, personal memory or paid API keys needed.
"""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import yaml

from jarvis.agents.supervisor import Orchestrator
from jarvis.bot.sensitive_turn import SensitiveTurn, current_sensitive_turn
from jarvis.config import Settings
from jarvis.db import get_conn, run_migrations
from jarvis.privacy_policy import DataPolicy
from jarvis.skills.registry import REPO_ROOT, SkillRegistry

pytestmark = pytest.mark.live

SERVERS = ("mcp-time", "mcp-notes", "mcp-reminders")
TOOLS = ("get_current_time", "create_note", "search_notes", "set_reminder")


class FixtureRegistry(SkillRegistry):
    """Expose only the four real operations under test, in stable receipt order."""

    def openai_tools(self, server_names=None):
        found = {s["function"]["name"]: s for s in super().openai_tools(server_names)}
        return [found[name] for name in TOOLS]

    async def call_for_subscription(self, name, arguments, server_names):
        # Only these synthetic records from the per-test database are public.
        if name not in TOOLS or tuple(server_names) != SERVERS:
            raise ValueError("operation outside fixture scope")
        result = await super().call(name, arguments, server_names)
        self.calls.append((name, arguments))
        return result, DataPolicy("approved_external", "synthetic-tool-result")


@pytest.fixture
async def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "live.db"))
    monkeypatch.setenv("JARVIS_COSTS_DB", str(tmp_path / "costs.db"))
    monkeypatch.setenv("JARVIS_VAULT_PATH", str(tmp_path / "absent.vault"))
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_TIMEZONE", "America/New_York")
    run_migrations()
    # Text only. Cloud hearing would require a key. Local hearing is never started here.
    settings = Settings(_env_file=None, deepgram_api_key="", jarvis_stt_provider="local",
                        jarvis_user_name="Tester")
    config = yaml.safe_load((REPO_ROOT / "config" / "mcp_servers.yaml").read_text())
    entries = [e for e in config["servers"] if e["name"] in SERVERS]
    assert sorted(e["name"] for e in entries) == sorted(SERVERS)
    path = tmp_path / "servers.yaml"
    path.write_text(yaml.safe_dump({"servers": entries}))
    registry = FixtureRegistry(path)
    registry.calls = []
    token = current_sensitive_turn.set(SensitiveTurn())
    try:
        await registry.start()
        orch = Orchestrator(
            settings,
            registry,
            str(uuid.uuid4()),
            mode="direct",
            allowed_servers=list(SERVERS),
            subscription_policy=DataPolicy("approved_external", "synthetic-live-fixture"),
        )
        yield settings, orch, registry.calls
    finally:
        current_sensitive_turn.reset(token)
        await registry.stop()


async def test_live_time_question_calls_time_tool(stack):
    _, orch, calls = stack
    reply = await orch.chat("what time is it?")
    assert reply
    assert any(name == "get_current_time" for name, _ in calls)


async def test_live_note_round_trip(stack):
    _, orch, calls = stack
    await orch.chat("Save a note titled Smoke Test with body 'the code is swordfish', tag smoke.")
    reply = await orch.chat("Search my notes for smoke and tell me the code.")
    names = [name for name, _ in calls]
    assert names.count("create_note") == 1
    assert "search_notes" in names
    assert names.index("create_note") < names.index("search_notes")
    assert "swordfish" in reply.lower()


async def test_live_set_reminder_writes_row(stack):
    settings, orch, calls = stack
    await orch.chat("Set a reminder to stretch in 2 hours.")
    assert any(name == "set_reminder" for name, _ in calls)
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM reminders WHERE message LIKE '%stretch%'").fetchall()
    assert len(rows) == 1
    due = datetime.fromisoformat(rows[0]["due_at"])
    now = datetime.now(ZoneInfo(settings.jarvis_timezone))
    assert timedelta(hours=1.5) < (due - now) < timedelta(hours=2.5)
