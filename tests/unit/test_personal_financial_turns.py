"""WS-01 / CX-47. No external service, personal history or live accounts."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pipecat.frames.frames import InterruptionFrame

from jarvis.bot import pipeline
from jarvis.bot.ordinary_voice import PRIVATE_REPLY
from jarvis.bot.subscription_llm import ACCOUNT_DETAILS_WITHHELD, SubscriptionVoiceLLMService
from jarvis.sensitive import detect_personal_account
from jarvis.voice_sources import VoiceSources
from tests.integration import test_ordinary_voice_privacy as voice

runtime = voice.runtime
fakes = voice.fakes
session = voice.session


@pytest.mark.parametrize("text", [
    "What was my last deposit?", "Show my direct deposits.", "When did my paycheck clear?",
    "How much was deposited yesterday?", "What was our most recent direct deposit?",
    "Did the paycheck clear?", "Has the direct deposit hit yet?", "How much did I deposit?",
    "What was my take-home pay?", "Show my pay stubs.", "When did I get paid?",
    "List my pending withdrawals.", "What was our last bank transfer?",
    "What were my last three deposits?", "Did my check get deposited?", "What is my balance?",
    "How much did my employer deposit?", "When did the money hit my account?", "What's my next payday?",
])
def test_transaction_questions_are_private(text):
    assert detect_personal_account(text)


@pytest.mark.parametrize("text", [
    "What is a deposit?", "How does direct deposit work?", "What is a paycheck?",
    "What is compound interest?", "How do I deposit a check?", "Explain my calendar.",
    "How do banks clear checks?", "Show the weather radar.", "What about yesterday?",
    "What is a routing number?", "How do payroll taxes work?", "Did I transfer the files?",
    "How long does a direct deposit take to clear?", "How do I calculate paycheck taxes?",
    "How can I improve my balance on one foot?", "How much?", "What date?",
])
def test_public_questions_stay_available(text):
    assert not detect_personal_account(text)


@pytest.mark.parametrize("text", [
    "How much?", "And the one before that?", "What date?", "How about Friday?",
    "When exactly?", "Was there another one?", "How much came in?", "Tell me about the last one.",
])
def test_short_follow_ups_need_private_context(text):
    assert detect_personal_account(text, follow_up=True)
    assert not detect_personal_account(text)


async def test_spoken_and_typed_share_private_context_without_dispatch(session, monkeypatch):
    runtime, service, pair, pusher, native = session
    runtime.alive = True

    async def confirm(frame):
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)

    pusher.push.side_effect = confirm
    persist = Mock()
    monkeypatch.setattr(pipeline, "_persist", persist)
    try:
        for index, text in enumerate([
            "What was my last deposit?", "When did it clear?", "What about the previous one?",
            "Show my direct deposits.", "How much was it?", "When did my paycheck clear?",
            "And yesterday?", "Was that before taxes?", "How much?", "And the one before that?",
        ]):
            if index % 2:
                assert await pipeline.start_typed_turn(runtime, pusher, pair, text, f"typed:{index}")
            else:
                await voice.spoken(runtime, pair.user(), text)
            assert pusher.push.await_args.args[0].text == PRIVATE_REPLY
            assert not native.requests
            assert text not in repr(pair.user().context.get_messages())
        persist.assert_not_called()
        ordinary = ["How does direct deposit work?", "What about yesterday?", "Show the weather radar."]
        for text in ordinary:
            await voice.spoken(runtime, pair.user(), text)
        assert [args["messages"][-1]["content"] for _, args in native.requests] == ordinary
    finally:
        await service.cleanup()


def test_retained_history_and_tool_data_are_withheld_before_projection():
    messages = [
        {"role": "user", "content": "When did my paycheck clear?"},
        {"role": "assistant", "content": "Checking."},
        {"role": "user", "content": "How much was it?"},
        {"role": "tool", "content": '{"amount": "synthetic-amount"}'},
        {"role": "user", "content": "Summarize the latest report."},
        {"role": "tool", "content": '{"last_deposit": "synthetic-one"}'},
        {"role": "user", "content": "Summarize another report."},
        {"role": "tool", "content": {"paycheck": "synthetic-two"}},
        {"role": "assistant", "content": "Your direct deposit was synthetic-three."},
        {"role": "user", "content": [{"type": "text", "text": "Show my paychecks."}]},
        {"role": "user", "content": "What is a direct deposit?"},
        {"role": "tool", "content": "From the bank: account number 000123456789 was paid $420.00."},
    ]
    sources = VoiceSources()
    context = SimpleNamespace(get_messages=lambda: messages)
    service = SimpleNamespace(sources=sources)
    for _ in range(2):
        SubscriptionVoiceLLMService._withhold_account_details(service, context)
        for i in (0, 2, 3, 5, 7, 8, 9):
            assert messages[i]["content"] == ACCOUNT_DETAILS_WITHHELD
        assert messages[1]["content"] == "Checking."
        assert messages[10]["content"] == "What is a direct deposit?"
        assert "000123456789" not in messages[11]["content"]
        assert "$420.00" in messages[11]["content"]
