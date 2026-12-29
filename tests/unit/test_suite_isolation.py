"""The suite must never point at the developer's real vault or cost ledger,
nor start the sidecar's reminder poller.

tests/conftest.py sets both paths at import time. It used setdefault, so a
JARVIS_VAULT_PATH exported in the shell won and the suite loaded real
credentials (2026-09-23). Live runs (RUN_LIVE=1) deliberately use the real
vault and ledger, so they are the one case this does not apply to.
"""
import os
from pathlib import Path
import subprocess
import sys

import pytest

CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"
SWITCH = "JARVIS_REMINDER_NOTIFICATIONS_ENABLED"


def _throwaway(name: str) -> bool:
    return "mortimer-test-" in os.environ.get(name, "")


def test_real_vault_is_never_the_test_vault():
    if os.environ.get("RUN_LIVE") == "1":
        return  # live runs use the real vault on purpose (conftest exemption)
    assert _throwaway("JARVIS_VAULT_PATH"), os.environ.get("JARVIS_VAULT_PATH")


def test_real_cost_ledger_is_never_the_test_ledger():
    if os.environ.get("RUN_LIVE") == "1":
        return
    assert _throwaway("JARVIS_COSTS_DB"), os.environ.get("JARVIS_COSTS_DB")


def _child(code: str, tmp_path, **settings) -> str:
    """Run `code` in a fresh process, after nothing but the given settings."""
    env = {k: v for k, v in os.environ.items() if k not in (SWITCH, "RUN_LIVE")}
    env.update(JARVIS_DB_PATH=str(tmp_path / "child.db"),
               JARVIS_KEY_HEALTH_ENABLED="false", PYTHONDONTWRITEBYTECODE="1", **settings)
    return subprocess.run([sys.executable, "-c", code, str(CONFTEST)], env=env,
                          cwd=CONFTEST.parents[1], capture_output=True, text=True,
                          timeout=120, check=True).stdout.strip()


# The real sidecar import, with the thread's start recorded instead of run.
IMPORT_SIDECAR = """
import runpy, sys
runpy.run_path(sys.argv[1])
from jarvis.admin.reminder_notifier import ReminderNotifier
started = []
ReminderNotifier.start = lambda self: started.append(self)
import jarvis.admin.server
print("started" if started else "not started")
"""

SHOW_SWITCH = f"""
import os, runpy, sys
runpy.run_path(sys.argv[1])
print(repr(os.environ.get({SWITCH!r})))
"""


@pytest.mark.parametrize("inherited", [{}, {SWITCH: "1"}, {SWITCH: "true"}])
def test_sidecar_import_never_starts_the_reminder_poller(tmp_path, inherited):
    assert _child(IMPORT_SIDECAR, tmp_path, **inherited) == "not started"
    assert not (tmp_path / "child.db").exists()


@pytest.mark.parametrize("inherited", [{}, {SWITCH: "1"}, {SWITCH: "false"}])
def test_live_runs_keep_the_callers_reminder_setting(tmp_path, inherited):
    # Only conftest runs here: no sidecar, no service, no vault.
    assert _child(SHOW_SWITCH, tmp_path, RUN_LIVE="1", **inherited) == repr(inherited.get(SWITCH))
