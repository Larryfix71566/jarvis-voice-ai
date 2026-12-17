"""Offline checks for the release runner. No real accounts, keys or network."""
import json
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts import deploy_verify as check


@pytest.mark.parametrize("body,accepted", [
    ("def test_ok(): pass", True),
    ("def test_missing(): pytest.skip('missing display')", False),
    ("def test_failure(): assert False", False),
    ("@pytest.mark.xfail\ndef test_xfail(): assert False", False),
    ("pytest.skip('unavailable', allow_module_level=True)", False),
    ("@pytest.mark.live\ndef test_unexpected(): pass", False),
    ("", False),
])
def test_real_pytest_child_rejects_incomplete_results(tmp_path, body, accepted):
    (tmp_path / "tests/evals").mkdir(parents=True)
    (tmp_path / "tests/evals/sub_agent_evals.py").write_text("import pytest\n" + body + "\n")
    result = subprocess.run([sys.executable, "-I", "-B", check.__file__, "--group", "evals"],
                            env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin",
                                 "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                            cwd=tmp_path, capture_output=True, timeout=30)
    assert (result.returncode == 0) == accepted, result.stdout


@pytest.mark.parametrize("bad", ["omitted", "extra", "duplicate", "renamed", "missing_marker"])
def test_exact_live_inventory_required_before_dispatch(bad):
    import pytest as framework
    def item(name, live=True):
        return SimpleNamespace(nodeid=name, get_closest_marker=lambda key: live)
    selected = [item(name) for name in check.SUPERVISOR]
    if bad == "omitted":
        selected.pop()
    if bad == "extra":
        selected.append(item("unexpected"))
    if bad == "duplicate":
        selected.append(selected[0])
    if bad == "renamed":
        selected[0] = item("unknown")
    if bad == "missing_marker":
        selected[0] = item(selected[0].nodeid, False)
    with pytest.raises(framework.exit.Exception):
        check.Coverage("supervisor").pytest_collection_finish(SimpleNamespace(items=selected))


def test_offline_partition_defers_only_the_identified_live_tests():
    guard = check.Coverage("offline")
    guard.pytest_deselected([SimpleNamespace(nodeid=n) for n in check.WEATHER + check.SUPERVISOR])
    session = SimpleNamespace(items=[
        SimpleNamespace(nodeid=f"tests/{suite}/test_example.py::test_it", get_closest_marker=lambda key: None)
        for suite in ("unit", "ci", "integration")
    ])
    guard.pytest_collection_finish(session)
    with pytest.raises(check.Incomplete):
        guard.check(0)
    for item in session.items:
        guard.pytest_runtest_logreport(SimpleNamespace(nodeid=item.nodeid, when="call", passed=True))
    assert guard.check(0) == 3
    with pytest.raises(check.Incomplete):
        guard.check(143)
    guard.pytest_deselected([SimpleNamespace(nodeid="unexpected")])
    with pytest.raises(pytest.exit.Exception):
        guard.pytest_collection_finish(session)


def test_environment_isolation(tmp_path, monkeypatch):
    for key in ("USER", "LOGNAME", "LANG", "SHELL", "TMPDIR"):
        monkeypatch.setenv(key, "synthetic")
    for key in check.SUBSCRIPTION_PATHS:
        monkeypatch.setenv(key, str(tmp_path))
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "JARVIS_VAULT_PATH", "RUN_LIVE",
                "PYTEST_ADDOPTS", "JARVIS_COSTS_DB", "JARVIS_DB_PATH"):
        monkeypatch.setenv(key, "never-inherit")
    for group in ("offline", "weather", "supervisor", "gateway", "evals"):
        env = check.environment(tmp_path, tmp_path, group)
        assert "never-inherit" not in env.values()
        assert env["PYTHON_DOTENV_DISABLED"] == "1"
        assert ("RUN_LIVE" in env) == (group in check.LIVE)
        assert ("PHONE_REMOTE_AUTHORITY_OWNER_BIN" in env) == (group == "offline")
        assert set(check.SUBSCRIPTION_PATHS).issubset(env) == (group == "supervisor")
        if group in check.LIVE:
            assert env["JARVIS_LLM_ACCESS_MODE"] == "subscription_only"


def test_missing_explicit_live_confirmation_refuses_before_tests(tmp_path, monkeypatch):
    monkeypatch.delenv("RUN_LIVE", raising=False)
    with pytest.raises(check.Incomplete, match="RUN_LIVE"):
        check.verify(tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("provider,cost,count,ok", [
    ("subscription", None, 3, True), ("subscription", 0, 2, False),
    ("subscription", 0.5, 3, False), ("openrouter", 0, 4, False),
])
def test_subscription_only_ledger(tmp_path, provider, cost, count, ok):
    db = tmp_path / "test.db"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE llm_calls(provider TEXT, computed_cost REAL)")
        c.executemany("INSERT INTO llm_calls VALUES (?, ?)", [(provider, cost)] * count)
    if ok:
        check.check_ledger(db)
    else:
        with pytest.raises(check.Incomplete):
            check.check_ledger(db)


def test_api_sign_in_is_not_a_subscription(monkeypatch, tmp_path):
    def fake(*args, **kwargs):
        return SimpleNamespace(stdout=json.dumps(dict(loggedIn=True, authMethod="apiKey", subscriptionType="max")))
    monkeypatch.setattr(check.subprocess, "run", fake)
    env = dict.fromkeys(("HOME", "USER", "LOGNAME", "PATH", "LANG", "TMPDIR", *check.SUBSCRIPTION_PATHS), "fixture")
    with pytest.raises(check.Incomplete):
        check.check_subscription(env, tmp_path)


def test_only_four_expected_live_nodes_can_be_deferred(tmp_path):
    # Run a real child pytest process with four deferred cases. An added
    # live-marked case must invalidate the run even when the rest all pass.
    for name in ("unit", "ci", "integration"):
        folder = tmp_path / "tests" / name
        folder.mkdir(parents=True)
        (folder / f"test_{name}.py").write_text("def test_normal(): pass\n")
    for node in check.WEATHER + check.SUPERVISOR:
        file, case = node.split("::")
        with (tmp_path / file).open("a") as f:
            f.write(f"import pytest\n@pytest.mark.live\ndef {case}(): raise AssertionError\n")
    cmd = [sys.executable, "-I", "-B", check.__file__, "--group", "offline"]
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    good = subprocess.run(cmd, env=env, cwd=tmp_path, capture_output=True, timeout=30)
    assert good.returncode == 0, good.stdout
    (folder / "test_extra.py").write_text("import pytest\n@pytest.mark.live\ndef test_new(): pass\n")
    extra = subprocess.run(cmd, env=env, cwd=tmp_path, capture_output=True, timeout=30)
    assert extra.returncode != 0 and b"unexpected test selection" in extra.stdout + extra.stderr


@pytest.mark.parametrize("status", [0, 1, 143])
def test_child_exit_short_circuits_before_live_credentials(tmp_path, monkeypatch, status):
    monkeypatch.setenv("RUN_LIVE", "1")
    calls = []

    def fake(command, **kwargs):
        calls.append(command[-1])
        assert "RUN_LIVE" not in kwargs["env"]
        return SimpleNamespace(returncode=status)

    for key in ("USER", "LOGNAME", "LANG", "SHELL", "TMPDIR"):
        monkeypatch.setenv(key, "fixture")
    monkeypatch.setattr(check.subprocess, "run", fake)
    with pytest.raises(check.Incomplete, match="offline verification failed|missing offline completion tally"):
        check.verify(tmp_path)
    assert calls == ["offline"]
