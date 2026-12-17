"""Synthetic exchanges only. No real transport or automatic historical replay."""
from types import SimpleNamespace

import pytest

from jarvis import memory_extraction
from jarvis import memory_extraction_worker as worker
from jarvis.db import get_conn, now_iso, run_migrations
from jarvis.memory_admission import cancel_job
from jarvis.memory_model import MemoryModelUnavailable
from jarvis.memory_recovery import inventory


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "test #1.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(path))
    monkeypatch.setenv("JARVIS_MEMORY_AUTOMATION_ENABLED", "false")

    def refuse(*args):
        raise MemoryModelUnavailable("private-canary")

    monkeypatch.setattr(memory_extraction, "make_memory_async_client", refuse)
    conn = get_conn(path)
    run_migrations(conn)
    yield conn, path
    conn.close()


def add(conn, *roles, session="s"):
    for role in roles:
        conn.execute(
            "INSERT INTO conversations(session_id,role,content,created_at) VALUES(?,?,?,?)",
            (session, role, "private-canary", now_iso()),
        )
    conn.commit()


def jobs(conn):
    return conn.execute("SELECT * FROM memory_admission_jobs ORDER BY id").fetchall()


def enabled(monkeypatch):
    monkeypatch.setenv("JARVIS_MEMORY_AUTOMATION_ENABLED", "true")
    return SimpleNamespace(jarvis_memory_automation_enabled=True)


@pytest.mark.asyncio
async def test_failed_pair_precedes_cursor_and_survives_rewind(db, monkeypatch, caplog):
    conn, path = db
    settings = SimpleNamespace()
    add(conn, "user")
    await worker.tick_once(settings)
    add(conn, "assistant", "user")
    original = worker._set_cursor
    with monkeypatch.context() as patch:
        def crash(*args):
            assert len(jobs(conn)) == 1
            raise RuntimeError("interrupted")
        patch.setattr(worker, "_set_cursor", crash)
        assert (await worker.tick_once(settings))["error"]
    assert worker._set_cursor is original
    assert worker._get_cursor(conn) == 1
    monkeypatch.setattr(worker, "extract_from_exchange", lambda *a, **kw: pytest.fail("replayed"))
    assert (await worker.tick_once(settings))["cursor"] == 3
    job, = jobs(conn)
    assert (job["user_turn_id"], job["assistant_turn_id"]) == (1, 2)
    assert job["last_error_code"] == "route_unavailable"
    assert job["status"] == "pending" and job["attempts"] == 0
    assert "private-canary" not in str(dict(job)) + caplog.text
    assert inventory(path, user_id="local") == {
        "recorded_pairs": 1, "untracked_pairs": 0, "pending_user_turns": 1,
    }
    assert worker.process_admission_jobs(settings)["claimed"] == 0
    assert cancel_job(conn, job_id=job["id"], now_iso=now_iso())
    worker._set_cursor(conn, 0)
    conn.commit()
    assert (await worker.tick_once(settings))["exchanges"] == 0
    assert jobs(conn)[0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_insert_failure_preserves_pair_for_restart(db):
    conn, _ = db
    add(conn, "user")
    await worker.tick_once(SimpleNamespace())
    add(conn, "assistant")
    conn.execute("CREATE TRIGGER refuse BEFORE INSERT ON memory_admission_jobs "
                 "BEGIN SELECT RAISE(ABORT, 'failure'); END")
    assert (await worker.tick_once(SimpleNamespace()))["error"]
    assert worker._get_cursor(conn) == 1 and worker._get_pending(conn, "s")
    conn.execute("DROP TRIGGER refuse")
    assert (await worker.tick_once(SimpleNamespace()))["cursor"] == 2
    assert len(jobs(conn)) == 1


@pytest.mark.asyncio
async def test_refusal_then_recovery_only_after_both_gates(db, monkeypatch):
    conn, _ = db
    add(conn, "user", "assistant")
    settings = SimpleNamespace(jarvis_memory_automation_enabled=True)
    await worker.tick_once(settings)
    assert worker.process_admission_jobs(settings)["claimed"] == 0
    enabled(monkeypatch)

    def refuse(*args):
        raise MemoryModelUnavailable("private-canary")

    assert worker.process_admission_jobs(settings, extractor=refuse)["deferred"] == 1
    job, = jobs(conn)
    assert job["attempts"] == 0 and job["status"] == "pending"
    assert worker.process_admission_jobs(settings, extractor=refuse)["claimed"] == 0
    assert worker.process_admission_jobs(
        settings, extractor=lambda *a: {"facts": [], "observations": []},
        now_iso_value=job["next_attempt_at"],
    )["extracted"] == 1
    assert jobs(conn)[0]["stage"] == "classify"


@pytest.mark.asyncio
async def test_delete_before_recovery_cancels_without_provider(db, monkeypatch):
    conn, _ = db
    add(conn, "user", "assistant")
    await worker.tick_once(SimpleNamespace())
    conn.execute("DELETE FROM conversations WHERE id=1")
    conn.commit()
    worker.process_admission_jobs(enabled(monkeypatch), extractor=lambda *a: pytest.fail("deleted"))
    assert jobs(conn)[0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_deleted_pending_and_wrong_owner_never_submitted(db, monkeypatch):
    conn, _ = db
    add(conn, "user")
    await worker.tick_once(SimpleNamespace())
    conn.execute("DELETE FROM conversations WHERE id=1")
    add(conn, "assistant", "user", "assistant")
    conn.execute("UPDATE conversations SET user_id='another' WHERE id=4")
    conn.commit()
    monkeypatch.setattr(worker, "extract_from_exchange", lambda *a, **kw: pytest.fail("invalid"))
    assert (await worker.tick_once(SimpleNamespace()))["exchanges"] == 0
    assert not jobs(conn)


@pytest.mark.asyncio
async def test_same_session_invalid_then_valid_empty_no_lock(db, monkeypatch):
    conn, path = db
    add(conn, "user", "assistant", "user", "assistant")
    replies = iter(["bad", '{"facts":[],"observations":[]}'])

    async def reply(*args):
        conn.execute("BEGIN IMMEDIATE")
        conn.rollback()
        return next(replies)

    monkeypatch.setattr(memory_extraction, "_request_exchange_candidate_text", reply)
    assert (await worker.tick_once(SimpleNamespace()))["exchanges"] == 2
    job, = jobs(conn)
    assert job["last_error_code"] == "invalid_response"
    assert inventory(path, user_id="local", limit=2)["untracked_pairs"] == 1
    assert inventory(path, user_id="another")["recorded_pairs"] == 0
    with pytest.raises(ValueError):
        inventory(path, user_id="local", limit=501)
    assert len(jobs(conn)) == 1


@pytest.mark.asyncio
async def test_replay_after_route_restored_finishes_once_and_never_resurrects(db, monkeypatch):
    conn, path = db
    add(conn, "user", "assistant")
    await worker.tick_once(SimpleNamespace())
    settings = enabled(monkeypatch)
    calls = []

    def extract(*args):
        calls.append(args[-1])
        return {"facts": [], "observations": []}

    for stage in ("extracted", "classified", "applied"):
        assert worker.process_admission_jobs(settings, extractor=extract)[stage] == 1
    assert jobs(conn)[0]["status"] == "complete"
    worker._set_cursor(conn, 0)
    conn.commit()
    assert (await worker.tick_once(settings, admission_extractor=extract))["exchanges"] == 0
    assert calls == [2]
    assert inventory(path, user_id="local")["recorded_pairs"] == 1
    assert conn.execute("SELECT count(*) FROM memories").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_other_owners_pair_waits_for_its_owner(db, monkeypatch):
    conn, _ = db
    add(conn, "user", "assistant")
    conn.execute("UPDATE conversations SET user_id='another'")
    conn.commit()
    monkeypatch.setattr(worker, "extract_from_exchange", lambda *a, **kw: pytest.fail("wrong user"))
    assert (await worker.tick_once(SimpleNamespace()))["exchanges"] == 0
    assert jobs(conn)[0]["last_error_code"] == "owner_unavailable"
    assert worker.process_admission_jobs(
        enabled(monkeypatch), extractor=lambda *a: pytest.fail("wrong user"),
    )["claimed"] == 0
