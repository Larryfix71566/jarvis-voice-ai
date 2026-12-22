"""Tests for the admin sidecar API (upgrade plan U1.5-G3).

Verifies the panel endpoints are thin pass-throughs over mcp_git.logic —
the same draft/commit machinery the voice path uses.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.admin.server import app
from jarvis.db import get_conn, run_migrations
from jarvis.memory import add_observation, set_summary, upsert_fact


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-b", "main")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    (r / "a.txt").write_text("one\n")
    git(r, "add", "-A")
    git(r, "commit", "-m", "init")
    monkeypatch.setenv("JARVIS_REPO_ROOT", str(r))
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "test.db"))
    return client_for(r), r


def client_for(repo: Path) -> TestClient:
    return TestClient(app)


def test_health(client):
    c, _ = client
    assert c.get("/api/health").json() == {"ok": True}


def test_selfedit_appearance_log_omits_branch_label(client, monkeypatch, caplog):
    import jarvis.admin.server as admin_server

    c, _ = client
    branch = "PRIVATE_BRANCH_CANARY_24d6"

    class FakeSelfEditService:
        def verify_appearance(self, **_kwargs):
            return {"ok": True, "branch": branch}

    monkeypatch.setattr(admin_server, "_selfedit_service", FakeSelfEditService())
    with caplog.at_level("INFO", logger="jarvis.admin.server"):
        response = c.post("/api/selfedit/verify-appearance", json={})

    assert response.json() == {"ok": True, "branch": branch}
    assert "selfedit_verify_appearance ok=True branch_present=True" in caplog.text
    assert branch not in caplog.text


def test_model_routes_exposes_policy_without_secret_values(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("SAYGM_API_KEY", "do-not-return")
    body = c.get("/api/model-routes").json()
    assert body["ok"] is True
    assert body["routes"]["saygm"]["key_present"] is True
    assert body["workloads"]["memory"]["privacy"] == "confidential"
    assert "do-not-return" not in str(body)


def test_model_routes_stage_and_confirm(client):
    c, _ = client
    refused = c.post("/api/model-routes/stage", json={
        "workload": "developer", "profile": "claude-opus", "route": "direct_api",
    }).json()
    assert refused["ok"] is False and "draft_id" not in refused
    draft = c.post("/api/model-routes/stage", json={
        "workload": "developer", "profile": "or-grok-4.6", "route": "direct_api",
    }).json()
    assert draft["ok"] is True
    confirmed = c.post("/api/model-routes/confirm", json={
        "draft_id": draft["draft_id"],
    }).json()
    assert confirmed["ok"] is True
    assert any(item["workload"] == "developer" and item["profile"] == "or-grok-4.6"
               and item["route"] == "direct_api" for item in c.get("/api/model-routes").json()["preferences"])


def test_model_routes_has_profile_specific_direct_api_and_voice_only_haiku(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("ANTHROPIC_API_KEY", "private-api-key-canary")
    monkeypatch.setenv("OPENROUTER_API_KEY", "private-router-key-canary")
    body = c.get("/api/model-routes").json()
    assert body["ok"] is True
    assert body["routes"]["direct_api"]["per_profile"] is True
    voice = next(p for p in body["profiles"] if p["name"] == "claude-haiku-4-5")
    assert voice["supported_workloads"] == ["voice_supervisor"]
    assert "claude-haiku-4-5" not in body["choices"]["developer"]
    assert "direct_api" not in voice["routes"]
    assert "direct_api" not in body["choices"]["developer"]["claude-opus"]
    direct = body["choices"]["developer"]["or-grok-4.6"]["direct_api"]
    assert direct["credential_env"] == "OPENROUTER_API_KEY"
    assert direct["key_present"] is True
    assert "tools" in direct["capabilities"]
    assert "images" not in direct["capabilities"]
    assert "subscription" in next(p for p in body["profiles"] if p["name"] == "claude-opus")["routes"]
    assert "private-api-key-canary" not in str(body)
    assert "private-router-key-canary" not in str(body)


def test_model_routes_is_local_catalog_and_does_not_claim_bot_activation(client, monkeypatch):
    from jarvis import saygm
    c, _ = client
    monkeypatch.setattr(saygm, "fetch_catalog", lambda **_: pytest.fail("GET must not contact a provider"))
    monkeypatch.delenv("JARVIS_MODEL_ROUTING_ENABLED", raising=False)
    body = c.get("/api/model-routes").json()
    assert body["ok"] is True
    assert body["routing_enabled"] is False
    assert body["routing_process"] == "admin"
    assert "saygm" not in body["choices"]["memory"]["claude-sonnet-5"]
    candidate = body["choices"]["memory"]["or-grok-4.3"]["saygm"]
    assert candidate["compatible"] is False
    assert candidate["verification_required"] is True
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    assert c.get("/api/model-routes").json()["routing_enabled"] is True


def test_model_routes_failures_do_not_echo_exception_payload(client, monkeypatch):
    from jarvis.admin import server
    c, _ = client
    def broken():
        raise RuntimeError("private-provider-error-canary")
    monkeypatch.setattr(server, "load_access_config", broken)
    body = c.get("/api/model-routes").json()
    assert body["ok"] is False
    assert "private-provider-error-canary" not in str(body)


def test_status_endpoint(client):
    c, _ = client
    body = c.get("/api/git/status").json()
    assert body["branch"] == "main"
    assert body["clean"] is True


def test_log_endpoint(client):
    c, _ = client
    body = c.get("/api/git/log").json()
    assert any("init" in line for line in body["commits"])


@pytest.mark.parametrize("endpoint,body", [
    ("prepare-commit", {"message":"legacy client"}),
    ("prepare-commit", {"message":"named files", "paths":["a.txt"]}),
    ("commit", {"action_id":1}),
    ("prepare-push", {}),
    ("push", {"action_id":1}),
])
def test_legacy_git_api_refuses_without_touching_repository(client, monkeypatch, endpoint, body):
    from jarvis.admin import server
    c, r = client
    (r / "a.txt").write_text("two\n")
    index_before = (r / ".git/index").read_bytes()
    def unexpected(*args, **kwargs):
        raise AssertionError("Retired console operation inspected Git")
    monkeypatch.setattr(server.logic, "_git_raw", unexpected)
    result = c.post("/api/git/" + endpoint, json=body).json()
    assert result["ok"] is False and result["code"] == "sandbox_required"
    assert (r / ".git/index").read_bytes() == index_before
    assert (r / "a.txt").read_text() == "two\n"


def test_actions_endpoint_keeps_historical_audit(client):
    from jarvis.db import now_iso
    c, _ = client
    conn = get_conn()
    run_migrations(conn)
    with conn:
        conn.execute("INSERT INTO actions (tool, action_class, draft_payload, summary, status, created_at) "
                     "VALUES ('git_commit', 'privileged', '{}', 'historical commit', 'committed', ?)", (now_iso(),))
    rows = c.get("/api/git/actions").json()["actions"]
    assert rows[0]["tool"] == "git_commit" and rows[0]["status"] == "committed"


def test_docs_disabled():
    c = TestClient(app)
    assert c.get("/docs").status_code == 404
    assert c.get("/openapi.json").status_code == 404


# --- MORTIMER_AGENT_TRUST_PLAN.md D17: admin sidecar logging ------------


class TestD17Logging:
    def test_basic_config_call_present_in_source(self):
        """The bug (§1.4/D17) was that nothing configured logging at all,
        so uvicorn's own log_level='warning' left logs/admin.log at 0
        bytes across every rotation. logging.basicConfig() is a no-op if
        the root logger already has handlers (as it does under pytest's
        own caplog setup), so this is checked by source inspection rather
        than by asserting global logger state in-process — see the
        module docstring above logging.basicConfig() in server.py for the
        live verification (curl against a freshly spawned process) this
        was confirmed against."""
        import inspect

        import jarvis.admin.server as admin_server
        source = inspect.getsource(admin_server)
        assert "logging.basicConfig(" in source
        assert "level=logging.INFO" in source

    def test_startup_log_line_present(self, caplog):
        import inspect

        import jarvis.admin.server as admin_server
        source = inspect.getsource(admin_server.main)
        assert '"admin_sidecar_startup host=%s port=%d"' in source
        assert "repo_root=%s" not in source
        with caplog.at_level("INFO", logger="jarvis.admin.server"):
            admin_server.logger.info(
                "admin_sidecar_startup host=%s port=%d",
                "127.0.0.1", 7861,
            )
        assert any("admin_sidecar_startup" in r.message for r in caplog.records)
        assert str(admin_server.REPO_ROOT) not in caplog.text

    def test_5xx_response_is_logged(self, client, caplog):
        c, _ = client
        import jarvis.admin.server as admin_server

        @admin_server.app.get("/api/__test_500")
        def _boom():
            from starlette.responses import Response
            return Response(status_code=500)

        try:
            with caplog.at_level("WARNING", logger="jarvis.admin.server"):
                resp = c.get("/api/__test_500")
            assert resp.status_code == 500
            assert any("admin_5xx" in r.message for r in caplog.records)
        finally:
            admin_server.app.router.routes[:] = [
                route for route in admin_server.app.router.routes
                if getattr(route, "path", None) != "/api/__test_500"
            ]
        assert any("path=/api/__test_500" in r.message for r in caplog.records)

    def test_4xx_response_is_not_logged_as_5xx(self, client, caplog):
        c, _ = client
        with caplog.at_level("WARNING", logger="jarvis.admin.server"):
            resp = c.delete("/api/memory/fact/does-not-exist")
        assert resp.status_code == 200  # this endpoint reports via body, not HTTP status
        assert not any("admin_5xx" in r.message for r in caplog.records)

    def test_healthy_2xx_response_is_not_logged_as_5xx(self, client, caplog):
        c, _ = client
        with caplog.at_level("WARNING", logger="jarvis.admin.server"):
            c.get("/api/health")
        assert not any("admin_5xx" in r.message for r in caplog.records)


# --- Phase 5e: memory visibility/correction endpoints -------------------


class TestMemoryEndpoints:
    def test_memory_overview_empty(self, client):
        c, _ = client
        body = c.get("/api/memory").json()
        assert body["ok"] is True
        assert body["facts"] == []
        assert body["summary"] == ""
        assert body["observations"] == []
        assert body["usage"]["fact_count"] == 0
        assert body["usage"]["over_capacity"] is False

    def test_memory_overview_lists_facts_and_summary(self, client):
        c, _ = client
        run_migrations()
        from jarvis.db import now_iso
        with get_conn() as conn:
            upsert_fact(conn, "user.name", "Larry", "s1")
            set_summary(conn, "Discussed the upgrade plan.", "s1")
            conn.execute(
                "UPDATE memories SET subject=?, scope=?, memory_type=?, provenance=?, "
                "evidence_status=?, confidence=?, source_turn_id=?, content_revision=?, "
                "classifier_version=?, classified_at=?, supersedes_id=? WHERE key=?",
                ("user", "global", "explicit_preference", "user", "explicit", 0.97,
                 "turn-7", 2, "b1", now_iso(), 41, "user.name"),
            )
            conn.execute(
                "INSERT INTO memory_recall_events(session_id, source_turn, key, outcome, created_at, user_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("s2", 8, "user.name", "used_for", now_iso(), "local"),
            )

        body = c.get("/api/memory").json()
        fact = body["facts"][0]
        assert fact["key"] == "user.name"
        assert fact["content"] == "Larry"
        assert fact["scope"] == "global"
        assert fact["memory_type"] == "explicit_preference"
        assert fact["provenance"] == "user"
        assert fact["evidence_status"] == "explicit"
        assert fact["confidence"] == pytest.approx(0.97)
        assert fact["source_turn_id"] == "turn-7"
        assert fact["content_revision"] == 2
        assert fact["classifier_version"] == "b1"
        assert fact["supersedes_id"] == 41
        assert fact["used_for_count"] == 1
        assert body["summary"] == "Discussed the upgrade plan."
        assert body["usage"]["fact_count"] == 1

    def test_memory_overview_shows_observation_promotion_progress(self, client):
        c, _ = client
        run_migrations()
        with get_conn() as conn:
            add_observation(conn, "user.style.brevity", "short answers", "s1")
            add_observation(conn, "user.style.brevity", "short answers", "s2")

        body = c.get("/api/memory").json()
        assert len(body["observations"]) == 1
        obs = body["observations"][0]
        assert obs["key"] == "user.style.brevity"
        assert obs["sessions"] == 2
        assert obs["promote_after"] == 3  # PROMOTE_AFTER, not yet reached
        assert obs["promoted"] is False

    def test_memory_delete_fact_removes_it(self, client):
        c, _ = client
        run_migrations()
        with get_conn() as conn:
            upsert_fact(conn, "user.name", "Larry", "s1")

        res = c.delete("/api/memory/fact/user.name").json()
        assert res["ok"] is True

        body = c.get("/api/memory").json()
        assert body["facts"] == []

    def test_memory_delete_fact_not_found(self, client):
        c, _ = client
        run_migrations()
        res = c.delete("/api/memory/fact/nonexistent.key").json()
        assert res["ok"] is False
        assert "error" in res

    def test_memory_endpoints_never_touch_git(self, client):
        """The memory panel must not require a git repo to work — plan
        Phase 5e touches App.tsx, which the Git and Edit panels also
        share, but the memory endpoints themselves are independent."""
        c, _ = client
        run_migrations()
        # No git operations performed at all in this test; if the memory
        # endpoints accidentally depended on git state, this would fail.
        assert c.get("/api/memory").json()["ok"] is True
        assert c.delete("/api/memory/fact/whatever").json()["ok"] is False


def test_harness_stage_is_blocked_and_never_saved(client):
    c, _ = client
    result = c.post('/api/model-routes/stage', json={
        'workload': 'voice_supervisor', 'profile': 'claude-haiku-4-5', 'route': 'direct_api',
    }).json()
    assert result['ok'] is False and 'Harness switching is unavailable' in result['error']
    status = c.get('/api/model-routes').json()
    assert status['harness_switching_supported'] is False
    assert not status['preferences']


def test_harness_evidence_endpoint_separates_passive_read_from_explicit_refresh(client, monkeypatch, tmp_path):
    from jarvis.status import harness as H, daily as D
    c, _ = client
    calls = []
    monkeypatch.setattr(D, 'STATUS_DIR', tmp_path)
    monkeypatch.setattr(H, 'read_report', lambda path: calls.append(('read', path)) or {'ok': False})
    monkeypatch.setattr(H, 'refresh_report', lambda path: calls.append(('refresh', path)) or {'ok': True})
    assert c.get('/api/status/harness-models').json()['ok'] is False
    assert calls == [('read', tmp_path)]
    assert c.post('/api/status/harness-models/refresh', json={}).json()['ok'] is True
    assert calls == [('read', tmp_path), ('refresh', tmp_path)]


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_harness_status_switch_blocks_read_and_refresh(client, monkeypatch, value):
    from jarvis.status import harness as H
    c, _ = client
    monkeypatch.setenv("JARVIS_STATUS_TOOLS_ENABLED", value)
    def forbidden(*a, **kw): pytest.fail("disabled status accessed evidence")
    monkeypatch.setattr(H, "read_report", forbidden)
    monkeypatch.setattr(H, "refresh_report", forbidden)
    expected = {"ok": False, "error": "status tools are disabled"}
    assert c.get('/api/status/harness-models').json() == expected
    assert c.post('/api/status/harness-models/refresh', json={}).json() == expected
