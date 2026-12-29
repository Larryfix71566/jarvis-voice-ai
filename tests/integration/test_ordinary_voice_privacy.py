"""Ordinary entry points with a real voice service and an offline recording client."""
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.frames.frames import LLMContextFrame, TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection

from jarvis.bot import pipeline as bot, subscription_llm
from jarvis.bot.ordinary_voice import CONNECT, HOST_PUBLIC, PRIVATE_REPLY, loopback_speech_url
from jarvis.bot.sensitive_turn import current_sensitive_turn
from tests.integration import test_bot_wiring as wiring
from tests.unit.test_subscription_voice import Native

runtime = wiring.runtime
fakes = wiring.fakes
Service = subscription_llm.SubscriptionVoiceLLMService
DOWN = FrameDirection.DOWNSTREAM


@pytest.fixture
def session(runtime, fakes, monkeypatch, tmp_path):
    from jarvis.db import get_conn
    from jarvis.memory import upsert_fact
    with get_conn() as db:
        upsert_fact(db, "user.location.home", "REMEMBERED_PLACE", None)
    monkeypatch.setenv("JARVIS_TOOL_MENU_DIR", str(tmp_path / "menus"))
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_VOICE_STREAMING_ENABLED", "0")
    monkeypatch.setattr(subscription_llm, "SubscriptionVoiceLLMService", Service)
    monkeypatch.setattr(subscription_llm, "record_execution_result", Mock())
    native = Native()
    monkeypatch.setattr(subscription_llm, "make_route_client", lambda _: native)
    holder = current_sensitive_turn.set(runtime.sensitive_turn)
    pusher = Mock(push=AsyncMock())
    try:
        pipeline, service, pair, _ = bot.build_pipeline(wiring.FakeTransport(), runtime, pusher)
        service.push_frame = AsyncMock()
        service.push_error = AsyncMock()
        injector = next(step for step in pipeline.processors if isinstance(step, bot.VoiceWorkflowInjector))
        async def invoke():
            frame = LLMContextFrame(pair.user().context)
            await runtime.foreground_requests.before_push(pair.user(), frame)
            injector._on_context(frame.context)
            await service.process_frame(frame, DOWN)
        pair.user().push_context_frame = invoke
        runtime.foreground_requests.cancel = AsyncMock()
        yield runtime, service, pair, pusher, native
    finally:
        current_sensitive_turn.reset(holder)


async def spoken(runtime, user, text):
    # Use the actual finalized source and SDK transcription aggregator. No
    # serialized label or manually inserted public user message is involved.
    frame = TranscriptionFrame(text, "listener", "synthetic-ts", finalized=True)
    owner = runtime.foreground_requests
    await owner.before_push(owner.input_source, frame)
    await user._handle_transcription(frame)
    await user.push_aggregation()


ACCOUNT_TURNS = [
    "What's my checking account balance?",
    "How much do I have in my savings account?",
]
# Larry, 2026-12-29 (CX-50): the value is masked and the rest goes.
MASKED_TURNS = [
    "My account number is 000123456789.",
    "My card is 4111 1111 1111 1111, can you save it?",
    "My social security number is 123-45-6789.",
]


async def test_ordinary_requests_reach_the_model_and_account_details_do_not(session):
    runtime, service, pair, pusher, native = session
    user = pair.user()
    runtime.voice_sources.append(user, CONNECT, policy=HOST_PUBLIC)
    await user.push_context_frame()
    asked = ["What's on my calendar tomorrow?", "Summarize my unread email from Erin.",
             "Plan a weekend in Asheville, and keep in mind that my knee is bad."]
    for text in asked:
        await spoken(runtime, user, text)
    assert [args["messages"][-1]["content"] for _, args in native.requests] == [CONNECT, *asked]
    pusher.push.assert_not_awaited()
    for text in ACCOUNT_TURNS:
        before = len(native.requests)
        await spoken(runtime, user, text)
        assert pusher.push.await_args.args[0].text == PRIVATE_REPLY
        assert len(native.requests) == before, text
    for text in MASKED_TURNS:
        before = len(native.requests)
        await spoken(runtime, user, text)
        assert len(native.requests) == before + 1, text
        assert "kept on this Mac]" in repr(native.requests[-1][1]["messages"])
    # A kept-back turn leaves nothing behind and does not poison the session.
    await spoken(runtime, user, "What's the weather like?")
    assert native.requests[-1][1]["messages"][-1]["content"] == "What's the weather like?"
    sent = repr(native.requests)
    for secret in ("000123456789", "4111", "123-45-6789", "checking account balance"):
        assert secret not in sent
    await service.cleanup()


async def test_greeting_interrupted_by_the_user_does_not_block_the_next_turn(session):
    """2026-12-22 14:47:03: "Hello." over the greeting was refused, as was every later turn."""
    runtime, service, pair, _, native = session
    user = pair.user()
    runtime.voice_sources.append(user, CONNECT, policy=HOST_PUBLIC)
    await user.push_context_frame()
    # What an interrupted reply can leave: assistant text the host cannot match.
    user.context.add_message({"role": "assistant", "content": "Good afternoon, how can"})
    assert runtime.voice_sources.policy_for_context(user.context).level == "confidential"
    await spoken(runtime, user, "Hello.")
    assert native.requests[-1][1]["messages"][-1]["content"] == "Hello."
    await service.cleanup()


async def test_account_number_in_a_tool_result_is_blanked(session):
    runtime, service, pair, _, native = session
    context = pair.user().context
    message = {"role": "tool", "tool_call_id": "t1",
               "content": "From the bank: account number 000123456789 was paid $420.00."}
    context.add_message(message)
    service._withhold_account_details(context)
    assert "000123456789" not in message["content"] and "$420.00" in message["content"]
    await service.cleanup()


async def test_typed_turns_and_approvals_follow_the_same_rule(session, monkeypatch):
    runtime, service, pair, pusher, native = session
    runtime.alive = True
    async def confirm(frame):
        from pipecat.frames.frames import InterruptionFrame
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)
    pusher.push.side_effect = confirm
    persist = Mock()
    monkeypatch.setattr(bot, "_persist", persist)
    assert await bot.start_typed_turn(runtime, pusher, pair, "Draft a note to the plumber.", "typed:one")
    assert await bot.start_typed_turn(runtime, pusher, pair, ACCOUNT_TURNS[0], "typed:two")
    assert not await bot.start_typed_turn(runtime, pusher, pair, ACCOUNT_TURNS[0], "approval:three")
    assert await bot.start_typed_turn(runtime, pusher, pair, "Approved. Go ahead.", "approval:four")
    assert len(native.requests) == 2
    assert await bot.start_typed_turn(runtime, pusher, pair, MASKED_TURNS[0], "typed:five")
    assert len(native.requests) == 3
    assert "000123456789" not in repr(native.requests) + repr(persist.call_args_list)
    await service.cleanup()


async def test_spoken_model_switch_is_answered_by_the_host(session, monkeypatch):
    from jarvis.model_routing import resolve_model_route
    from jarvis.subscription import SubscriptionCapabilityError
    runtime, service, pair, pusher, native = session
    user = pair.user()
    checked = []
    async def receipt(resolved, context):
        checked.append(resolved.model)
        assert context is user.context
        if resolved.model == "claude-fable-5-2":
            raise SubscriptionCapabilityError("no receipt")
    monkeypatch.setattr(service, "verify_model", receipt)
    def said():
        return pusher.push.await_args.args[0].text
    assert service.resolved.model == "claude-sonnet-5-5"
    assert runtime.voice_routes["model"] == "Sonnet 5.5"
    await spoken(runtime, user, "Switch to Fable.")
    assert "staying on Sonnet 5.5" in said() and service.resolved.model == "claude-sonnet-5-5"
    assert resolve_model_route("voice_supervisor").model == "claude-sonnet-5-5"
    await spoken(runtime, user, "Hey Mortimer, switch your model to Opus five point five, please.")
    assert said() == "Done. I’m on Opus 5.5 now."
    assert service.resolved.model == "claude-opus-5-5"
    assert runtime.voice_routes["model"] == "Opus 5.5"
    # Saved, so the next session starts on it.
    assert resolve_model_route("voice_supervisor").model == "claude-opus-5-5"
    await spoken(runtime, user, "What model are you using?")
    assert said() == "I’m running on Opus 5.5."
    await spoken(runtime, user, "Switch to Opus 9.")
    assert "I don’t have Opus 9 set up" in said()
    assert native.requests == [], "no model saw any of these turns"
    await spoken(runtime, user, "Use Opus to plan the garage.")
    assert len(native.requests) == 1 and native.requests[0][0].workload == "voice_supervisor"
    assert checked == ["claude-fable-5-2", "claude-opus-5-5"]
    await service.cleanup()


@pytest.mark.parametrize("url,allowed", [
    ("http://127.0.0.1:7863", True), ("http://[::1]:7863", True),
    ("https://example.org", False), ("http://127.0.0.1.example.org", False),
    ("http://127.0.0.1@example.org", False), ("", False),
])
def test_private_playback_requires_local_speech_endpoint(url, allowed):
    assert loopback_speech_url(url) is allowed

async def test_reconnect_starts_with_new_sources_over_same_memory_database(session):
    runtime, old_service, pair, pusher, native = session
    runtime.voice_sources.append(pair.user(), "PRIOR_SESSION_NOTE")
    fresh = bot.Runtime(settings=runtime.settings, registry=None, session_id="new-session")
    _, service, new_pair, _ = bot.build_pipeline(wiring.FakeTransport(), fresh, pusher)
    service.push_frame = AsyncMock()
    service.push_error = AsyncMock()
    fresh.voice_sources.append(new_pair.user(), CONNECT, policy=HOST_PUBLIC)
    await service.process_frame(LLMContextFrame(new_pair.user().context), DOWN)
    assert len(native.requests) == 1
    assert "PRIOR_SESSION_NOTE" not in repr(native.requests)
    assert "REMEMBERED_PLACE" in repr(native.requests)
    assert fresh.voice_sources is not runtime.voice_sources
    await old_service.cleanup()
    await service.cleanup()
