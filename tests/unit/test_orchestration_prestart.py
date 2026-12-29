"""WS-42: one Claude CLI kept started for the next routing decision.

The CLI is a small real script, so process start, pipes, signals and cleanup
are real. It answers with a routing decision and records what it was given.
"""
import asyncio
import json
import os
import signal
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from jarvis import subscription as S
from jarvis.agents import orchestration as O
from jarvis.bot.sensitive_turn import SensitiveTurn, current_sensitive_turn
from jarvis.privacy_policy import DataPolicy

DECISION = json.dumps({"steps": [{"agent_name": "librarian", "task": "Save it."}], "ask_user": None})
MODEL = "claude-fable-5-2"
# Like the real CLI in text mode: it needs a first byte, then reads to the end.
CLI = '''#!{python}
import json, os, sys
folder = {folder!r}
def note(kind, value):
    with open(os.path.join(folder, kind), "a") as f: f.write(json.dumps(value) + "\\n")
note("started", [os.getpid(), sys.argv[1:], os.getcwd()])
first = os.read(0, 8)
note("first", first.decode())
rest = sys.stdin.buffer.read()
note("requests", [os.getpid(), (first + rest).decode()])
if os.path.exists(os.path.join(folder, "fail")): sys.exit(3)
if os.path.exists(os.path.join(folder, "hang")):
    import time; time.sleep(60)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                   "result": {decision!r}, "usage": {{}}}}))
'''


class Cli:
    def __init__(self, folder: Path):
        self.folder, self.path = folder, folder / "claude"
        self.path.write_text(CLI.format(python=sys.executable, folder=str(folder), decision=DECISION))
        self.path.chmod(0o755)

    def _read(self, kind):
        path = self.folder / kind
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    started = property(lambda self: self._read("started"))
    requests = property(lambda self: self._read("requests"))

    async def waiting(self, count=1):
        """Until `count` CLIs have started and hold their first bytes."""
        for _ in range(500):
            if len(self._read("first")) >= count:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"only {len(self._read('first'))} waiting")


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def cli(tmp_path, monkeypatch):
    fake = Cli(tmp_path)
    monkeypatch.setenv(S.COMMAND_ENV["claude"], str(fake.path))
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "1")
    monkeypatch.setenv(O.ORCHESTRATOR_ENABLED_ENV, "1")
    monkeypatch.delenv(O.PRESTART_ENV, raising=False)
    monkeypatch.setattr(O, "record_execution_result", lambda *_a, **_k: None)
    token = current_sensitive_turn.set(SensitiveTurn())
    yield fake
    current_sensitive_turn.reset(token)


async def decide(prestart=None, transcript="save this"):
    return await O.decide_route(
        system_prompt="Route it.", transcript=transcript, note="", tail="",
        data_policy=DataPolicy("approved_external", "test"), agent_names=["librarian"],
        client_factory=prestart.client if prestart else None)


def hand_off(prestart, steps):
    async def step(arguments):
        steps.append(arguments)
        return "done"
    return O.build_hand_off_tool(step, agent_names=["librarian"], system_prompt="Route it.",
                                 user_text=lambda: "save this",
                                 context_policy=lambda: DataPolicy("approved_external", "test"),
                                 prestart=prestart)[1]


@pytest.mark.parametrize("value,on", [(None, True), ("1", True), ("", True), ("0", False),
                                      ("false", False), (" No ", False), ("OFF", False)])
def test_the_switch(value, on):
    env = {} if value is None else {O.PRESTART_ENV: value}
    assert O.prestart_enabled({**env, O.ORCHESTRATOR_ENABLED_ENV: "1"}) is on
    assert O.prestart_enabled(env) is False


async def test_a_waiting_cli_gets_the_same_request_a_cold_one_gets(cli):
    cold = await decide()
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting(2)
    assert len(cli.started) == 2 and len(cli.requests) == 1  # Started, but no request yet.
    assert await decide(prestart) == cold
    [first, second] = cli.requests
    assert first[1] == second[1] and first[0] != second[0]
    assert [row[1] for row in cli.started] == [S._claude_argv(MODEL)[1:]] * 2
    assert len(cli.started) == 2  # The decision started no CLI of its own.
    await prestart.aclose()


async def test_a_waiting_cli_holds_no_prompt_text(cli):
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting()
    pid = cli.started[0][0]
    os.kill(pid, 0)
    # As if Mortimer died: the pipe closes and the CLI acts on what it holds.
    prestart._cli._waiting.process.stdin.close()
    await prestart._cli._waiting.process.wait()
    assert cli.requests == [[pid, "SYSTEM: "]]
    await prestart.aclose()


async def test_each_waiting_cli_serves_one_decision_and_is_replaced(cli):
    prestart, steps = O.DecisionPrestart(), []
    prestart.start()
    await cli.waiting()
    handler = hand_off(prestart, steps)
    for turn in range(1, 4):
        assert str(await handler({})).startswith("done")
        await cli.waiting(turn + 1)
        assert len(cli.requests) == turn and len(cli.started) == turn + 1
    pids = [row[0] for row in cli.started]
    assert [row[0] for row in cli.requests] == pids[:3] and len(set(pids)) == 4
    assert [running(pid) for pid in pids] == [False, False, False, True]
    await prestart.aclose()
    assert not running(pids[3]) and len(cli.requests) == 3 and len(steps) == 3


async def test_closing_stops_the_waiting_cli_without_a_request(cli):
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting()
    pid, _, workdir = cli.started[0]
    await prestart.aclose()
    assert not running(pid) and cli.requests == [] and not Path(workdir).exists()
    prestart.ready()
    await asyncio.sleep(0.05)
    assert len(cli.started) == 1  # Nothing starts after the session ended.
    await decide(prestart)        # A late decision still works, from cold.
    assert len(cli.requests) == 1


async def test_closing_while_it_is_still_starting_leaves_nothing(cli):
    prestart = O.DecisionPrestart()
    prestart.start()
    await prestart.aclose()
    assert all(not running(row[0]) for row in cli.started) and cli.requests == []


async def test_building_the_tool_alone_starts_no_cli(cli):
    prestart = O.DecisionPrestart()
    assert str(await hand_off(prestart, [])({})).startswith("done")
    await asyncio.sleep(0.05)
    assert len(cli.started) == len(cli.requests) == 1  # The decision's own.


@pytest.mark.parametrize("spoil", ["died", "old", "yesterday", "arguments"])
async def test_an_unusable_waiting_cli_means_a_cold_start(cli, monkeypatch, spoil):
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting()
    pid = cli.started[0][0]
    waiting = prestart._cli._waiting
    if spoil == "died":
        os.kill(pid, signal.SIGKILL)
        await waiting.process.wait()
    elif spoil == "old":
        monkeypatch.setattr(S, "PRESTART_MAX_AGE_S", 0.0)
    elif spoil == "yesterday":
        prestart._cli._waiting = replace(waiting, day=date.today() - timedelta(days=1))
    else:
        waiting.argv.append("--other")
    assert (await decide(prestart)).steps[0].agent_name == "librarian"
    assert [row[0] for row in cli.requests] == [cli.started[1][0]] != [pid]
    await prestart.aclose()
    assert not running(pid)


async def test_a_waiting_cli_is_renewed_before_it_gets_old(cli, monkeypatch):
    monkeypatch.setattr(S, "PRESTART_MAX_AGE_S", 0.4)
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting(2)
    await prestart.aclose()
    assert all(not running(row[0]) for row in cli.started) and cli.requests == []


async def test_two_decisions_at_once_do_not_share_a_cli(cli):
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting()
    await asyncio.gather(decide(prestart, "first"), decide(prestart, "second"))
    assert len({row[0] for row in cli.requests}) == 2 == len(cli.started)
    await prestart.aclose()


async def test_a_cancelled_decision_stops_the_cli_it_took(cli):
    (cli.folder / "hang").touch()
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting()
    task = asyncio.create_task(hand_off(prestart, [])({}))
    while not cli.requests:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid, _, workdir = cli.started[0]
    assert not running(pid) and not Path(workdir).exists()
    await cli.waiting(2)  # The next decision has one again.
    await prestart.aclose()


async def test_a_waiting_cli_that_fails_reports_the_same_reason(cli):
    (cli.folder / "fail").touch()
    with pytest.raises(O.DecisionError) as cold:
        await decide()
    prestart = O.DecisionPrestart()
    prestart.start()
    await cli.waiting(2)
    with pytest.raises(O.DecisionError) as warm:
        await decide(prestart)
    assert vars(warm.value) == vars(cold.value) and warm.value.retryable
    await prestart.aclose()


async def test_a_refused_route_is_refused_the_same_and_starts_nothing(cli, monkeypatch):
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "0")
    with pytest.raises(O.DecisionError) as cold:
        await decide()
    prestart = O.DecisionPrestart()
    prestart.start()
    with pytest.raises(O.DecisionError) as warm:
        await decide(prestart)
    assert vars(warm.value) == vars(cold.value) and warm.value.reason == "orchestrator_route_refused"
    await prestart.aclose()
    assert cli.started == []


async def test_a_cli_that_cannot_start_never_raises(cli, monkeypatch):
    monkeypatch.setenv(S.COMMAND_ENV["claude"], str(cli.folder / "missing"))
    prestart = O.DecisionPrestart()
    prestart.start()
    await prestart._cli._starting
    assert prestart._cli._waiting is None
    await prestart.aclose()
