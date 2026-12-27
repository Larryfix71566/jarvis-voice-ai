import sys
from pathlib import Path

# Ensure the repository root is importable when pytest runs from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os
import tempfile

import pytest

# Test isolation for the credential vault (MORTIMER_CREDENTIAL_VAULT_
# PLAN.md): once a real data/secrets.vault exists on a dev machine,
# load_settings() — and jarvis.admin.server's IMPORT-TIME inject_env()
# call, which runs during collection, before any fixture — would decrypt
# real credentials into the test process environment. Point the vault at
# a nonexistent path at conftest-import time, which precedes every test-
# module import. Module-level on purpose: a fixture is too late for
# import-time side effects. Exemption: RUN_LIVE=1 runs deliberately use
# real credentials, which post-migration live in the vault — those keep
# real injection. test_vault.py's own autouse fixture overrides the path
# per-test to exercise a real (temp) vault.
if os.environ.get("RUN_LIVE") != "1":
    # Assigned, not setdefault (2026-09-23): an exported JARVIS_VAULT_PATH in
    # the developer's shell won the setdefault, so the suite decrypted the
    # real vault and two tests made real GitHub / council calls.
    os.environ["JARVIS_VAULT_PATH"] = os.path.join(
        tempfile.mkdtemp(prefix="mortimer-test-"), "no.vault")

# Test isolation for the cost ledger (MORTIMER_OPTIMIZATION_PLAN.md Phase 0;
# found 2026-09-03 while reevaluating Phase 3). jarvis.usage_ledger.DB_PATH
# — and the same line in jarvis/costs_api.py, scripts/cost_report.py and
# scripts/pull_openrouter_activity.py — resolves JARVIS_COSTS_DB at IMPORT
# time, anchored to the repo root on purpose (two writer processes, Phase
# 0b item 6). A fixture is therefore too late here for exactly the vault's
# reason above, and without this every pytest run that drives
# record_completion (the ScriptedClient loops in test_upgrade_agent.py,
# the fake sub-agent clients in test_subagent.py, ...) wrote zero-token
# rows into the REAL data/costs.db: 447 of the ledger's first 535 rows
# were test writes before this landed, and cost_report.py counted them as
# executor calls. Same RUN_LIVE exemption as the vault: live tests spend
# real money and belong in the real ledger.
if os.environ.get("RUN_LIVE") != "1":
    # Assigned for the same reason as the vault path above.
    os.environ["JARVIS_COSTS_DB"] = os.path.join(
        tempfile.mkdtemp(prefix="mortimer-test-"), "costs.db")

# Test isolation for the reminder notifier (WS-05, claim #547). Importing
# jarvis.admin.server starts a daemon thread that polls reminders every 30
# seconds for the rest of the process, in whatever database JARVIS_DB_PATH
# names at that moment: another test's temporary path, or the checkout's real
# data/jarvis.db when none is set. It created a file that
# test_storage_context.py asserts is absent. Set before collection because
# the thread starts at import. Assigned, so an enabled value in the shell does
# not win. Tests of the notifier build their own and are not affected; live
# runs keep the caller's setting.
if os.environ.get("RUN_LIVE") != "1":
    os.environ["JARVIS_REMINDER_NOTIFICATIONS_ENABLED"] = "false"

# Select verified bundled tokenizer bytes before any Pipecat imports can
# invoke its network downloader. Live runs keep their explicit resource setup.
if os.environ.get("RUN_LIVE") != "1":
    from scripts.check_test_nltk_data import verify as verify_test_nltk_data
    os.environ["NLTK_DATA"] = str(verify_test_nltk_data())

from jarvis.db import run_migrations


def pytest_collection_modifyitems(config, items):
    """`live` tests call real external APIs; they run only with RUN_LIVE=1."""
    if os.environ.get("RUN_LIVE") == "1":
        return
    skip_live = pytest.mark.skip(reason="live test — set RUN_LIVE=1 to enable")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """Point JARVIS_DB_PATH at a migrated temp database (notes/reminders tests)."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("JARVIS_DB_PATH", str(db_path))
    run_migrations()
    return db_path


@pytest.fixture(autouse=True)
def _stub_procedures_learning(monkeypatch):
    """Safety default (MORTIMER_MEMORY_PROCEDURES_PLAN.md D13): every call
    through jarvis.agents.delegate.build_delegate_tool's handler
    unconditionally spawns jarvis.procedures.learn_from_run as a
    fire-and-forget background task after the delegation returns. Left
    un-stubbed, any test that drives that handler (most of
    tests/unit/test_delegate.py and the delegating-mode tests in
    tests/unit/test_orchestrator.py) would silently trigger a real
    jarvis.config.load_settings() call — which reads this repo's real
    .env — and, if it succeeds, a real LLM network call plus a write
    against the real data/jarvis.db. Tests that want to exercise
    learn_from_run itself re-patch jarvis.agents.delegate.learn_from_run
    (or call jarvis.procedures.learn_from_run directly) within the test
    body, which overrides this default for that test only."""
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "jarvis.agents.delegate.learn_from_run", _noop, raising=False
    )


@pytest.fixture(scope="session")
def _tool_menu_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("tool-menus")


@pytest.fixture(autouse=True)
def _tool_menus_in_tmp(monkeypatch, _tool_menu_dir):
    """WS-40: native tool requests record their menu (for the capability
    receipt) under logs/tool-menus by default. Keep test runs out of the
    real checkout's logs folder."""
    monkeypatch.setenv("JARVIS_TOOL_MENU_DIR", str(_tool_menu_dir))


@pytest.fixture(autouse=True)
def _auth_disabled_by_default(monkeypatch):
    """Keep unrelated tests focused on their behavior; auth tests opt in."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")


@pytest.fixture(autouse=True)
def _stub_notice_outbox(monkeypatch):
    """Status spec T3.2: a delegation orphaned with no live session writes
    its result to the notice outbox (jarvis.notices -> JARVIS_DB_PATH, which
    defaults to the REAL data/jarvis.db). Several tests drive exactly that
    path (barge-in with no hook, the teardown drain tests), so the seam is
    stubbed by default, like learn_from_run above. Tests of the outbox
    itself re-patch jarvis.agents.delegate._to_outbox in their body."""
    monkeypatch.setattr(
        "jarvis.agents.delegate._to_outbox", lambda source, text: -1,
        raising=False,
    )
    # Review finding 5(b): a session left "live" by one test must not
    # receive another test's late results.
    from jarvis import notices

    notices._reset_live_session_for_tests()


@pytest.fixture(autouse=True)
def _daily_model_check_offline(monkeypatch, tmp_path):
    """WS-41: `jarvis.status.daily.main()` ends with the real daily model
    check. Two tests drive main() and stubbed only what comes before it, so
    each suite run fetched public pages, asked the Claude CLI on the
    developer's own login, wrote data/status/ and could queue a notice in
    the real database (found 2026-12-24). The files it left then changed the
    registry other tests read. Tests of run_daily pass their own status_dir
    and deps; the default run is refused here, and the files go to a
    temporary folder."""
    from jarvis.model_sync import available, run

    real = run.run_daily

    def offline(status_dir=run.STATUS_DIR, **kwargs):
        if kwargs.get("deps") is None:
            raise RuntimeError("the real daily model check is off in tests")
        return real(status_dir, **kwargs)

    monkeypatch.setattr(run, "run_daily", offline)
    monkeypatch.setattr(available, "AVAILABLE_PATH", tmp_path / "status" / "available_models.json")
    # daily.main() also writes the harness brief into the same folder.
    from jarvis.status import harness

    real_passive = harness.run_passive

    def passive(*, status_dir, **kwargs):
        if status_dir == run.STATUS_DIR:
            raise RuntimeError("the real harness brief is off in tests")
        return real_passive(status_dir=status_dir, **kwargs)

    monkeypatch.setattr(harness, "run_passive", passive)


@pytest.fixture
def subscription_without_carry(monkeypatch):
    """Run a test as if the Claude subscription carried only its own
    approved_external level, the rule before Larry's 2026-11-24 decision.

    The privacy gates still guard routes that cannot carry a level (SAYGM,
    a direct API); this keeps their refusal tests meaningful on the route
    fixtures those tests already build.
    """
    monkeypatch.setattr("jarvis.model_routing._TRUSTED_EXTERNAL_CARRY", {})
