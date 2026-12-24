"""Synthetic host records only. No installed Codex or account required."""

import json
from dataclasses import replace

import pytest

from jarvis.subscription import SubscriptionRuntimeError, _codex_argv
from jarvis.subscription_qualification import CodexEvidence, replay_codex

BASE = CodexEvidence(
    version="codex-cli 0.180.0",
    executable="/fixture/codex",
    pin="gpt-6.3-astra",
    qualified_pin="gpt-6.3-astra",
    workspace="affected",
    operation="new",
    endpoint="openai",
    billing="subscription",
    privacy="public",
    sandbox="read-only",
    approval="never",
    reviewer="absent",
    tier="standard",
    effort="medium",
    approved_effort="medium",
    managed_allowed=True,
    web=False,
    memory=False,
    mcp=False,
    tools=False,
    paid_fallback=False,
)
MESSAGE = {"type": "item.completed", "item": {"type": "agent_message", "text": "ok"}}
FINAL = {"type": "turn.completed", "model": BASE.pin}


def replay(e=BASE, events=(MESSAGE, FINAL), flags=(), position=1):
    argv = _codex_argv(e.pin, command=e.executable)
    argv[position:position] = flags
    return replay_codex(e, argv, "\n".join(map(json.dumps, events)))


@pytest.mark.parametrize(
    "delta",
    [
        {"sandbox": "workspace-write"},
        {"reviewer": "automatic"},
        {"approval": "on-request"},
        {"endpoint": "other"},
        {"managed_allowed": False},
        {"billing": "api"},
        {"tier": "unknown"},
        {"tier": "fast"},
        {"tier": "ultrafast"},
        {"effort": "high"},
        {"web": True},
        {"memory": True},
        {"mcp": True},
        {"tools": True},
        {"privacy": "protected"},
        {"paid_fallback": True},
        {"operation": "review"},
        {"operation": "fork"},
        {"operation": "resume"},
        {"workspace": "unknown"},
        {"qualified_pin": ""},
        {"version": "codex-cli 0.180.0-alpha"},
    ],
)
def test_effective_policy_denial(delta):
    with pytest.raises(SubscriptionRuntimeError):
        replay(replace(BASE, **delta))


@pytest.mark.parametrize("pos", [1, 2, -1])
@pytest.mark.parametrize(
    "flags",
    [
        ["--service-tier", "fast"],
        ["--enable", "memories"],
        ["--search"],
        ["--sandbox", "workspace-write"],
        ["-c", 'approval_reviewer="guardian"'],
        ["resume"],
        ["fork"],
        ["review"],
    ],
)
def test_override_at_any_level(pos, flags):
    with pytest.raises(SubscriptionRuntimeError):
        replay(flags=flags, position=pos)


@pytest.mark.parametrize(
    "events",
    [
        [MESSAGE],
        [MESSAGE, FINAL, FINAL],
        [MESSAGE, {"type": "turn.cancelled"}, FINAL],
        [MESSAGE, dict(FINAL, status="cancelled")],
        [MESSAGE, {"type": "turn.completed"}],
        [MESSAGE, dict(FINAL, model="other")],
        [dict(MESSAGE, model="other"), FINAL],
        [dict(MESSAGE, item=dict(MESSAGE["item"], phase="commentary")), FINAL],
        [dict(MESSAGE, item=dict(MESSAGE["item"], provisional=True)), FINAL],
        [
            {
                "type": "item.started",
                "item": {"type": "mcp_tool_call", "text": "CANARY"},
            },
            MESSAGE,
            FINAL,
        ],
    ],
)
def test_no_provisional_or_substituted_success(events):
    with pytest.raises(SubscriptionRuntimeError) as err:
        replay(events=events)
    assert "CANARY" not in str(err.value)


@pytest.mark.parametrize("family", ["sol", "terra"])
def test_retirement_requires_independent_new_qualification(family):
    old = "gpt-5.6-" + family
    e = replace(BASE, pin=old, qualified_pin=old)
    events = (MESSAGE, dict(FINAL, model=old))
    with pytest.raises(SubscriptionRuntimeError):
        replay(e, events)
    for workspace in ("uae_residency", "daybreak_blue"):
        assert replay(replace(e, workspace=workspace), events) == "ok"
    with pytest.raises(SubscriptionRuntimeError):
        replay(replace(e, operation="resume"))
    with pytest.raises(SubscriptionRuntimeError):
        replay(replace(e, pin=BASE.pin))
    assert replay() == replay(replace(BASE, reviewer="manual")) == "ok"
    luna = "gpt-5.6-luna"
    assert (
        replay(
            replace(BASE, pin=luna, qualified_pin=luna),
            (MESSAGE, dict(FINAL, model=luna)),
        )
        == "ok"
    )


def test_no_legacy_receipt_can_authorize_retired_model(monkeypatch):
    from jarvis import subscription

    monkeypatch.setattr(
        subscription, "codex_runtime_identity", lambda: pytest.fail("CLI ran")
    )
    assert BASE.version not in subscription.CODEX_VERIFIED_VERSIONS
    for pin in ("gpt-5.6-sol", "gpt-5.6-terra-2026-11-01", "openai/GPT-5.6-Sol"):
        with pytest.raises(subscription.SubscriptionCapabilityError, match="workspace"):
            subscription.validate_codex_capability_receipt(pin)


def test_multiple_unmarked_answers_and_malformed_items_fail_closed():
    for item in (MESSAGE, {"type": "item.started"}):
        with pytest.raises(SubscriptionRuntimeError):
            replay(events=(item, MESSAGE, FINAL))


def test_turn_identity_cannot_be_spliced():
    start = {"type": "turn.started", "turn_id": "first"}
    with pytest.raises(SubscriptionRuntimeError):
        replay(events=(start, MESSAGE, dict(FINAL, turn_id="second")))
    with pytest.raises(SubscriptionRuntimeError):
        replay(events=(start, start, MESSAGE, FINAL))
    assert replay(events=(start, MESSAGE, dict(FINAL, turn_id="first"))) == "ok"
