"""The offline half of tests/evals/orchestration_eval.py. A script stands in
for the CLI, so the real routing code runs and no account is used."""
import os
import sys

import pytest
import yaml

from jarvis.agents.orchestration import Decision, DecisionError, Step
from tests.evals import orchestration_eval as E

CLI = '''#!{python}
import json, os, sys
prompt = sys.stdin.read()
with open({log!r}, "a") as f: f.write(json.dumps(os.environ.get("JARVIS_DB_PATH", "")) + "\\n")
agent = "scheduler" if "water the plants" in prompt.split("exact words this turn")[1] else "librarian"
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "usage": {{}},
    "result": json.dumps({{"steps": [{{"agent_name": agent, "task": "t"}}], "ask_user": None}})}}))
'''


@pytest.fixture
def cli(tmp_path, monkeypatch):
    path = tmp_path / "claude"
    path.write_text(CLI.format(python=sys.executable, log=str(tmp_path / "log")))
    path.chmod(0o755)
    # run() sets these for its own process; monkeypatch puts them back.
    for name in ("JARVIS_DB_PATH", "JARVIS_MODEL_ROUTING_ENABLED", "JARVIS_SUBSCRIPTION_TEXT_ENABLED",
                 "JARVIS_ORCHESTRATOR_ENABLED"):
        monkeypatch.setenv(name, os.environ.get(name, ""))
    monkeypatch.setenv("JARVIS_CLAUDE_SUBSCRIPTION_COMMAND", str(path))
    monkeypatch.setenv("RUN_LIVE", "1")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_a, **_k: False)  # Never this Mac's own .env.
    monkeypatch.setattr(E, "PRESTART_GAP_S", 0.05)
    return tmp_path


def test_every_case_that_needs_a_specialist_is_scored_and_no_other():
    cases = yaml.safe_load(E.CASES_PATH.read_text(encoding="utf-8"))
    chosen = E.specialist_cases(cases)
    names = {agent["name"] for agent in E.roster()}
    assert all(E._normalize(case["expect"]) <= names for case in chosen)
    left = [case for case in cases if case not in chosen]
    assert left and all(case["expect"] == "none" for case in left)
    assert not any("tool" in case for case in chosen)


def test_the_prompt_is_the_production_one():
    prompt = E.production_prompt(E.roster())
    assert prompt.startswith("You are the routing step of") and "- app_builder (App Builder):" in prompt
    assert "{agent_catalog}" not in prompt and "{model_catalog}" not in prompt


async def test_scoring_counts_wrong_picks_questions_and_failures_as_misses(capsys):
    answers = {
        "right": Decision((Step("librarian", "t"),), "", "m"),
        "both": Decision((Step("librarian", "a"), Step("scheduler", "b")), "", "m"),
        "extra": Decision((Step("librarian", "a"), Step("analyst", "b")), "", "m"),
        "asks": Decision((), "Which one?", "m"),
    }

    async def decide(words):
        if words == "fails":
            raise DecisionError("orchestrator_quota", detail="allowance")
        return answers[words]

    cases = [{"input": "both", "expect": ["scheduler", "librarian"]}] + [
        {"input": words, "expect": "librarian"} for words in ("right", "extra", "asks", "fails")]
    results, times = await E.score(cases, decide)
    assert results == [("multi", True), ("librarian", True)] + [("librarian", False)] * 3
    assert len(times) == 4  # The failed call has no decision time.
    printed = capsys.readouterr().out
    assert "analyst: b" in printed and "asked: Which one?" in printed
    assert "orchestrator_quota allowance" in printed


def test_times():
    assert E.format_times([]) == "decision time: no decision succeeded"
    assert E.format_times([float(n) for n in range(10, 110, 10)]) == (
        "decision time: median 55 ms, p90 100 ms, 10 decisions")


@pytest.mark.parametrize("extra", [[], ["--prestart"]])
def test_a_whole_run_through_the_real_routing_step(cli, capsys, extra):
    assert E.main(["--only", "water the plants", "--runs", "2", *extra]) == 0
    printed = capsys.readouterr().out
    assert "Orchestrator routing: 2/2 = 100%" in printed and "2 decisions" in printed
    assert ("pre-start on" in printed) is bool(extra)
    assert len((cli / "log").read_text().splitlines()) == 2
    assert not os.path.exists(os.path.dirname(os.environ["JARVIS_DB_PATH"]))


def test_a_poor_score_fails_and_an_empty_choice_is_not_a_pass(cli, capsys):
    assert E.main(["--only", "weather in Berlin"]) == 1
    assert "MISS" in capsys.readouterr().out
    assert E.main(["--only", "no such words"]) == 2


def test_nothing_runs_without_the_live_switch(cli, monkeypatch):
    monkeypatch.delenv("RUN_LIVE")
    assert E.main([]) == 2 and not (cli / "log").exists()
