"""WS-42: pipeline wiring of the flag. Reuses the fixtures of test_bot_wiring."""

import pytest

from jarvis.bot.pipeline import build_pipeline

from tests.integration import test_bot_wiring as _bot_wiring
from tests.integration.test_bot_wiring import FakeTransport, _system_prompt_of

# Reuse test_bot_wiring's fixtures. Bound by assignment rather than imported by
# name, so pyflakes does not read each test's fixture argument as a redefinition.
fakes = _bot_wiring.fakes
runtime = _bot_wiring.runtime


def _tool_names(aggregators) -> list[str]:
    ctx = getattr(aggregators.user(), "context", None) or getattr(aggregators, "_context", None)
    return [t.name for t in ctx.tools.standard_tools]


def test_flag_off_keeps_delegate_task_first_in_the_menu(runtime, fakes, monkeypatch):
    monkeypatch.delenv("JARVIS_ORCHESTRATOR_ENABLED", raising=False)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "delegate_task" in llm.functions and "hand_off" not in llm.functions
    names = _tool_names(aggregators)
    assert names[0] == "delegate_task" and "hand_off" not in names
    prompt = _system_prompt_of(aggregators)
    assert "delegate_task" in prompt and "hand_off" not in prompt


@pytest.mark.parametrize("value", ["1", "true", "yes"])
def test_flag_on_swaps_delegate_task_for_hand_off(runtime, fakes, monkeypatch, value):
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_ENABLED", value)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "hand_off" in llm.functions and "delegate_task" not in llm.functions
    names = _tool_names(aggregators)
    assert names[0] == "hand_off" and "delegate_task" not in names
    assert names[1:] == [n for n in names[1:] if n != "hand_off"]
    prompt = _system_prompt_of(aggregators)
    assert "delegate_task" not in prompt
    assert "All specialist work is handed off with the hand_off tool." in prompt


def test_flag_on_registers_the_same_other_tools(runtime, fakes, monkeypatch):
    monkeypatch.delenv("JARVIS_ORCHESTRATOR_ENABLED", raising=False)
    _, off_llm, _, _ = build_pipeline(FakeTransport(), runtime)
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_ENABLED", "1")
    _, on_llm, _, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(set(off_llm.functions) - {"delegate_task"}) == sorted(set(on_llm.functions) - {"hand_off"})


async def test_flag_on_hand_off_runs_a_step_through_the_registered_handler(
        runtime, fakes, monkeypatch):
    """The registered hand_off decides (stubbed model call), then the step runs
    through the real delegate handler built by the pipeline."""
    from types import SimpleNamespace

    from jarvis.agents import orchestration as orch

    seen = {}

    async def fake_execute_chat(request, resolved, **kwargs):
        seen["workload"] = request.workload
        seen["policy"] = request.data_policy
        return SimpleNamespace(
            text='{"steps": [{"agent_name": "scheduler", "task": "Set an alarm."}], "ask_user": null}',
            model="claude-fable-5-2")

    monkeypatch.setattr(orch, "execute_chat", fake_execute_chat)
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_ENABLED", "1")
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    runtime.voice_state.user_text = "set an alarm for six"
    delivered = []

    class FakeParams:
        arguments = {"note": "alarm"}

        async def result_callback(self, result):
            delivered.append(result)

    await llm.functions["hand_off"](FakeParams())
    assert seen["workload"] == "orchestration"
    assert len(delivered) == 1
    assert str(delivered[0]).startswith("done\n[routed by claude-fable-5-2: scheduler]")


@pytest.mark.parametrize("orchestrator,prestart,kept", [
    (None, None, False), (None, "1", False), ("1", None, True), ("1", "0", False)])
def test_building_the_pipeline_prepares_but_never_starts_the_waiting_cli(
        runtime, fakes, monkeypatch, orchestrator, prestart, kept):
    from jarvis.agents import orchestration as orch

    for name, value in ((orch.ORCHESTRATOR_ENABLED_ENV, orchestrator), (orch.PRESTART_ENV, prestart)):
        monkeypatch.delenv(name, raising=False)
        if value is not None:
            monkeypatch.setenv(name, value)
    monkeypatch.setattr(orch.ClaudeTextPrestart, "schedule",
                        lambda *_a: pytest.fail("a CLI was started without a session"))
    build_pipeline(FakeTransport(), runtime)
    assert (getattr(runtime, "decision_prestart", None) is not None) is kept


# --- WS-42 fast path (JARVIS_ORCHESTRATOR_FAST_PATH) -------------------------

class _Params:
    def __init__(self, arguments, delivered):
        self.arguments = arguments
        self._delivered = delivered

    async def result_callback(self, result):
        self._delivered.append(result)


def _fast_path_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_ENABLED", "1")
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_FAST_PATH", "1")


def _no_router(monkeypatch):
    """Any routing call fails the test: a one-specialist turn must not route."""
    from jarvis.agents import orchestration as orch
    calls = []

    async def fake_execute_chat(request, resolved, **kwargs):
        calls.append(request.workload)
        raise AssertionError("the router was called on a one-specialist turn")

    monkeypatch.setattr(orch, "execute_chat", fake_execute_chat)
    return calls


def test_fast_path_alone_without_the_orchestrator_changes_nothing(runtime, fakes, monkeypatch):
    monkeypatch.delenv("JARVIS_ORCHESTRATOR_ENABLED", raising=False)
    _, off_llm, off_aggs, _ = build_pipeline(FakeTransport(), runtime)
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_FAST_PATH", "1")
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "hand_off" not in llm.functions
    assert _tool_names(aggregators) == _tool_names(off_aggs)
    assert _system_prompt_of(aggregators) == _system_prompt_of(off_aggs)


def test_fast_path_registers_both_tools_delegate_task_first(runtime, fakes, monkeypatch):
    _fast_path_env(monkeypatch)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "delegate_task" in llm.functions and "hand_off" in llm.functions
    names = _tool_names(aggregators)
    assert names[:2] == ["delegate_task", "hand_off"]
    assert names.count("delegate_task") == 1 and names.count("hand_off") == 1
    prompt = _system_prompt_of(aggregators)
    assert "When one specialist can do the whole request in one task, call delegate_task" in prompt
    assert "call hand_off once for the whole request" in prompt


def test_fast_path_keeps_every_other_tool(runtime, fakes, monkeypatch):
    monkeypatch.delenv("JARVIS_ORCHESTRATOR_ENABLED", raising=False)
    _, off_llm, off_aggs, _ = build_pipeline(FakeTransport(), runtime)
    _fast_path_env(monkeypatch)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(set(llm.functions) - {"hand_off"}) == sorted(off_llm.functions)
    assert [n for n in _tool_names(aggregators) if n != "hand_off"] == _tool_names(off_aggs)


async def test_fast_path_single_helper_turn_skips_the_router(runtime, fakes, monkeypatch, caplog):
    import logging

    caplog.set_level(logging.INFO)
    _fast_path_env(monkeypatch)
    router_calls = _no_router(monkeypatch)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    runtime.voice_state.user_text = "set an alarm for six"
    delivered = []
    await llm.functions["delegate_task"](
        _Params({"agent_name": "scheduler", "task": "Set an alarm for 6 AM."}, delivered))
    assert delivered == ["done"]
    assert router_calls == []
    assert "voice_fast_path agent=scheduler" in caplog.text
    assert "Set an alarm" not in caplog.text.split("voice_fast_path", 1)[1].splitlines()[0]


async def test_fast_path_multi_helper_turn_hands_off_both_steps(runtime, fakes, monkeypatch):
    from types import SimpleNamespace

    from jarvis.agents import orchestration as orch

    seen = []

    async def fake_execute_chat(request, resolved, **kwargs):
        seen.append(request.workload)
        return SimpleNamespace(
            text=('{"steps": [{"agent_name": "librarian", "task": "Save a note: plumber Tuesday."},'
                  ' {"agent_name": "scheduler", "task": "Remind me Monday at 9 AM."}],'
                  ' "ask_user": null}'),
            model="claude-fable-5-2")

    monkeypatch.setattr(orch, "execute_chat", fake_execute_chat)
    _fast_path_env(monkeypatch)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    runtime.voice_state.user_text = "save a note that the plumber comes Tuesday and remind me Monday"
    delivered = []
    await llm.functions["hand_off"](_Params({"note": "note and reminder"}, delivered))
    assert seen == ["orchestration"]
    assert len(delivered) == 1
    text = str(delivered[0])
    assert "[routed by claude-fable-5-2:" in text
    assert "librarian" in text and "scheduler" in text


async def test_fast_path_router_failure_starts_no_work(runtime, fakes, monkeypatch):
    from jarvis.agents import orchestration as orch

    async def timing_out(request, resolved, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(orch, "execute_chat", timing_out)
    _fast_path_env(monkeypatch)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    runtime.voice_state.user_text = "save a note and set a reminder"
    delivered = []
    await llm.functions["hand_off"](_Params({"note": "two things"}, delivered))
    assert len(delivered) == 1
    assert str(delivered[0]).startswith("FAILED:")
    assert "No work was started." in str(delivered[0])


async def test_fast_path_single_helper_failure_is_reported_not_rerouted(runtime, fakes, monkeypatch):
    from tests.integration import test_bot_wiring as bw
    from tests.unit.test_orchestrator import FakeSubAgent

    agents = bw._fake_sub_agents()
    agents["scheduler"] = FakeSubAgent("scheduler", result="FAILED: no clock")
    monkeypatch.setattr(bw.bp, "load_sub_agents", lambda settings, registry: agents)
    _fast_path_env(monkeypatch)
    router_calls = _no_router(monkeypatch)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    runtime.voice_state.user_text = "set an alarm for six"
    delivered = []
    await llm.functions["delegate_task"](
        _Params({"agent_name": "scheduler", "task": "Set an alarm for 6 AM."}, delivered))
    assert len(delivered) == 1
    assert "FAILED" in str(delivered[0])
    assert router_calls == []
