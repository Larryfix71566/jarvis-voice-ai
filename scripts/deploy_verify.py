"""Verify the Python portion of a release. Called by deploy_main.sh only.

Before opting in with RUN_LIVE=1, verify the signed-in Claude subscription
and that usage credits are disabled. Set absolute paths for the verified
Claude command, menu and receipt directory (SUBSCRIPTION_PATHS below).
Only the three named synthetic tests receive subscription access. An
unavailable prerequisite stops installation. No suite can opt out.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest

WEATHER = ("tests/integration/test_mcp_servers.py::test_mcp_web_server",)
SUPERVISOR = tuple("tests/integration/test_orchestrator_live.py::test_live_" + name
                   for name in ("time_question_calls_time_tool", "note_round_trip",
                                "set_reminder_writes_row"))
LIVE = {"weather": WEATHER, "supervisor": SUPERVISOR}
SUBSCRIPTION_PATHS = ("JARVIS_CLAUDE_SUBSCRIPTION_COMMAND", "JARVIS_TOOL_MENU_DIR",
                      "JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT")


class Incomplete(RuntimeError):
    """No production action is permitted after this error."""


class Coverage:
    """Require successful calls for the entire collection, including setup and teardown."""

    def __init__(self, group):
        self.group = group
        self.deselected = []
        self.selected = set()
        self.passed = set()
        self.incomplete = False

    def pytest_deselected(self, items):
        self.deselected.extend(item.nodeid for item in items)

    def pytest_collection_finish(self, session):
        import pytest
        self.selected = {item.nodeid for item in session.items}
        expected = LIVE.get(self.group)
        deferred = WEATHER + SUPERVISOR if self.group == "offline" else ()
        if self.group == "offline":
            for prefix in ("tests/unit/", "tests/integration/", "tests/ci/"):
                if not any(node.startswith(prefix) for node in self.selected):
                    pytest.exit(f"missing {prefix} tests", returncode=1)
        if (not self.selected or len(self.selected) != len(session.items)
                or sorted(self.deselected) != sorted(deferred)
                or (expected and self.selected != set(expected))
                or any(bool(item.get_closest_marker("live")) != bool(expected)
                       for item in session.items)):
            pytest.exit("unexpected test selection", returncode=1)

    def pytest_collectreport(self, report):
        if not report.passed:
            self.incomplete = True

    def pytest_runtest_logreport(self, report):
        if not report.passed or hasattr(report, "wasxfail"):
            self.incomplete = True
        if report.when == "call" and report.passed:
            self.passed.add(report.nodeid)

    def check(self, status):
        if status or self.incomplete or not self.selected or self.passed != self.selected:
            raise Incomplete("failed, skipped or missing test cases")
        return len(self.selected)


def run_group(group):
    if group == "gateway":
        directory = "services/mortimer-dev-gateway"
        if any(not (Path(directory) / name).is_file() for name in ("test_gateway.py", "test_mcp_stdio.py")):
            raise Incomplete("missing gateway test modules")
        suite = unittest.defaultTestLoader.discover(directory)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if (not result.wasSuccessful() or not result.testsRun or result.skipped
                or result.expectedFailures or result.unexpectedSuccesses):
            raise Incomplete("gateway tests incomplete")
        return result.testsRun

    import pytest
    args = ["-q", "--tb=short", "-rfEs", "-p", "no:cacheprovider"]
    if group == "offline":
        args += ["-m", "not live"]
    elif group == "evals":
        args.append("tests/evals/sub_agent_evals.py")
    else:
        args.extend(LIVE[group])
    coverage = Coverage(group)
    return coverage.check(pytest.main(args, plugins=[coverage]))


def environment(root, run, group):
    """Build from an allowlist, never from dotenv, the production vault or shell keys."""
    env = {key: os.environ[key] for key in ("USER", "LOGNAME", "LANG", "SHELL", "TMPDIR")}
    env.update(HOME=str(run / "home"), PATH=str(Path(sys.executable).parent) + ":" + os.environ["PATH"],
               PYTHONDONTWRITEBYTECODE="1", PYTHON_DOTENV_DISABLED="1",
               JARVIS_VAULT_PATH=str(run / "unavailable.vault"),
               JARVIS_DB_PATH=str(run / (group + ".db")),
               JARVIS_COSTS_DB=str(run / (group + "-costs.db")))
    if group == "offline":
        owner = root / "macos/MortimerHost/.build/debug/PhoneRemoteAuthorityOwner"
        env.update(PHONE_REMOTE_AUTHORITY_OWNER_BIN=str(owner),
                   PHONE_REMOTE_AUTHORITY_TEST_ROOT=str(root),
                   PHONE_REMOTE_AUTHORITY_PYTHON=sys.executable)
    if group in LIVE:
        env.update(RUN_LIVE="1", JARVIS_LLM_ACCESS_MODE="subscription_only")
    if group == "supervisor":
        env.update(HOME=os.environ["HOME"], JARVIS_MODEL_ROUTING_ENABLED="1",
                   JARVIS_SUBSCRIPTION_TOOLS_ENABLED="1", JARVIS_SUBSCRIPTION_TEXT_ENABLED="1")
        for key in SUBSCRIPTION_PATHS:
            value = Path(os.environ.get(key, ""))
            if not value.is_absolute() or not value.exists():
                raise Incomplete(f"missing verified path for {key}")
            env[key] = str(value)
    return env


def check_subscription(env, run):
    cli_env = {key: env[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "TMPDIR")}
    cli_env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
    result = subprocess.run([env[SUBSCRIPTION_PATHS[0]], "auth", "status", "--json"],
                            cwd=run, env=cli_env, capture_output=True, timeout=15, check=True)
    account = json.loads(result.stdout)
    if (account.get("loggedIn") is not True or account.get("authMethod") != "claude.ai"
            or str(account.get("subscriptionType")).lower() not in {"pro", "max"}):
        raise Incomplete("subscription sign-in required")


def check_ledger(path):
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("SELECT provider, count(*), sum(abs(coalesce(computed_cost, 0))) "
                          "FROM llm_calls GROUP BY provider").fetchall()
    if len(rows) != 1 or rows[0][0] != "subscription" or rows[0][1] < len(SUPERVISOR) or rows[0][2]:
        raise Incomplete("unexpected subscription test ledger")


def verify(run):
    if os.environ.get("RUN_LIVE") != "1":
        raise Incomplete("live verification requires RUN_LIVE=1 after confirming credits are disabled")
    root = Path.cwd()
    if (run / "unavailable.vault").exists() or (run / "supervisor-costs.db").exists():
        raise Incomplete("test directory is not fresh")
    (run / "home").mkdir(mode=0o700)
    for group in ("offline", "evals", "gateway", "weather", "supervisor"):
        env = environment(root, run, group)
        if group == "supervisor":
            check_subscription(env, run)
        log = run / (group + ".log")
        with log.open("x") as output:
            result = subprocess.run([sys.executable, "-I", "-B", __file__, "--group", group],
                                    env=env, stdout=output, stderr=subprocess.STDOUT)
        if result.returncode:
            raise Incomplete(f"{group} verification failed (see {log})")
        # A process exiting zero before the plugin finishes has no tally.
        with log.open("rb") as source:
            source.seek(max(0, log.stat().st_size - 128))
            last = source.read().splitlines()[-1:]
        match = re.fullmatch(rb"DEPLOY_VERIFIED " + group.encode() + rb" ([1-9][0-9]*)", last[0]) if last else None
        if not match:
            raise Incomplete(f"missing {group} completion tally")
        if group == "supervisor":
            check_ledger(Path(env["JARVIS_COSTS_DB"]))
        print(f"{group} passed {int(match[1])} tests without skips (see {log})", flush=True)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--group":
            sys.path.insert(0, str(Path.cwd()))
            count = run_group(sys.argv[2])
            print(f"\nDEPLOY_VERIFIED {sys.argv[2]} {count}", flush=True)
        else:
            verify(Path(sys.argv[1]))
    except Incomplete as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"verification unavailable ({type(exc).__name__})")
