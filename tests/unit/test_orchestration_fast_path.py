"""WS-42 fast path: one-specialist turns keep delegate_task, multi-step turns hand off.

Closure plan §10.4 row 5; architecture review 2026-11-29 fix 5. The flag is
JARVIS_ORCHESTRATOR_FAST_PATH, read only with JARVIS_ORCHESTRATOR_ENABLED on.
"""

import hashlib

import pytest

from jarvis import prompts as P
from jarvis.agents import orchestration as O
from jarvis.agents.delegate import build_delegate_tool
from jarvis.bot.tool_schemas import supervisor_tool_schemas
from tests.unit.test_orchestration_prompt import GOLDEN_MENU_ALL_FLAGS, GOLDEN_SHA256, _KW
from tests.unit.test_orchestrator import FakeSubAgent

_ALL = dict(ui_control=True, screen=True, clipboard=True, command_console=True,
            shared_content=True, status=True, progress=True, follow_up=True,
            weather=True, brief=True)


@pytest.mark.parametrize("value", ["1", "true", "TRUE", " yes "])
def test_fast_path_on_needs_both_flags(value):
    env = {"JARVIS_ORCHESTRATOR_ENABLED": "1", "JARVIS_ORCHESTRATOR_FAST_PATH": value}
    assert O.fast_path_enabled(env) is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "on"])
def test_fast_path_falsy_values(value):
    env = {"JARVIS_ORCHESTRATOR_ENABLED": "1", "JARVIS_ORCHESTRATOR_FAST_PATH": value}
    assert O.fast_path_enabled(env) is False


def test_fast_path_alone_without_the_orchestrator_is_off():
    assert O.fast_path_enabled({"JARVIS_ORCHESTRATOR_FAST_PATH": "1"}) is False
    assert O.fast_path_enabled({"JARVIS_ORCHESTRATOR_ENABLED": "0",
                                "JARVIS_ORCHESTRATOR_FAST_PATH": "1"}) is False


def test_fast_path_defaults_off(monkeypatch):
    monkeypatch.delenv("JARVIS_ORCHESTRATOR_FAST_PATH", raising=False)
    monkeypatch.setenv("JARVIS_ORCHESTRATOR_ENABLED", "1")
    assert O.fast_path_enabled() is False


def test_flag_off_prompt_still_byte_identical():
    assert hashlib.sha256(P.SUPERVISOR_PROMPT.encode()).hexdigest() == GOLDEN_SHA256


def test_existing_prompts_do_not_change_when_fast_path_is_off():
    assert P.build_supervisor_prompt(**_KW, fast_path=True) == P.build_supervisor_prompt(**_KW)
    assert (P.build_supervisor_prompt(**_KW, orchestrator=True)
            == P.build_supervisor_prompt(**_KW, orchestrator=True, fast_path=False))
    assert P.build_supervisor_prompt(**_KW, orchestrator=True).count("delegate_task") == 0


def test_fast_path_prompt_names_both_tools_and_keeps_all_13_rules():
    prompt = P.build_supervisor_prompt(**_KW, orchestrator=True, fast_path=True)
    assert "delegate_task" in prompt and "hand_off" in prompt
    assert P.FAST_PATH_INTRO in prompt
    rules = prompt.partition("\nRules:\n")[2]
    for n in range(1, 14):
        assert f"\n{n}. " in "\n" + rules, n
    assert "- librarian (Librarian): notes" in prompt


def test_fast_path_prompt_routes_by_number_of_specialists():
    t = P.SUPERVISOR_PROMPT_FAST_PATH
    # One specialist, one task: delegate_task. Several: one hand_off, never mixed.
    assert "When one specialist can do the whole request in one task, call delegate_task" in t
    assert "call hand_off once for the whole request" in t
    assert "never several delegate_task calls" in t
    assert "never delegate_task and hand_off in the same reply" in t
    assert "1. Before every delegate_task or hand_off call," in t
    assert "A result starting ASK_USER: is the router's question" in t
    assert "never retry a FAILED hand_off as delegate_task calls" in t


def test_fast_path_prompt_keeps_rule_8_verbatim():
    # model_profile still rides on delegate_task in a one-specialist turn.
    assert P._rule(8, P.SUPERVISOR_PROMPT_FAST_PATH) == P._rule(8)
    for n in (3, 5, 6, 7, 9, 10, 12, 13):
        assert P._rule(n, P.SUPERVISOR_PROMPT_FAST_PATH) == P._rule(n), n


def test_fast_path_prompt_formal_personality():
    prompt = P.build_supervisor_prompt(**_KW, orchestrator=True, fast_path=True,
                                       personality="formal")
    assert P.PERSONA_FORMAL in prompt and P.TONE_PLAYFUL not in prompt


def test_menu_without_hand_off_schema_is_unchanged():
    schema, _ = build_delegate_tool({"librarian": FakeSubAgent("librarian")})
    names = [s["function"]["name"] for s in supervisor_tool_schemas(schema, **_ALL)]
    assert names == GOLDEN_MENU_ALL_FLAGS


def test_fast_path_menu_is_delegate_task_then_hand_off_then_the_rest():
    delegate_schema, _ = build_delegate_tool({"librarian": FakeSubAgent("librarian")})

    async def step(arguments):
        return "done"

    hand_off_schema, _ = O.build_hand_off_tool(
        step, agent_names=["librarian"], system_prompt="x", user_text=lambda: "",
        conversation=lambda: [], context_policy=lambda: None, session_id="s")
    names = [s["function"]["name"] for s in supervisor_tool_schemas(
        delegate_schema, hand_off_schema=hand_off_schema, **_ALL)]
    assert names == ["delegate_task", "hand_off"] + GOLDEN_MENU_ALL_FLAGS[1:]
