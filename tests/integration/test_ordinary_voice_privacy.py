"""Ordinary entry points with a real voice service and an offline recording client."""
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.frames.frames import LLMContextFrame, TranscriptionFrame, TTSSpeakFrame
from pipecat.processors.frame_processor import FrameDirection

from jarvis.bot import pipeline as bot, subscription_llm
from jarvis.bot.ordinary_voice import CONNECT, HOST_PUBLIC, PRIVATE_REPLY, loopback_speech_url
from jarvis.bot.sensitive_turn import current_sensitive_turn
from jarvis.privacy_policy import DataPolicy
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
        upsert_fact(db, "user.location.home", "PRIVATE_PLACE_CANARY", None)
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


async def test_normal_startup_then_mixed_spoken_turns(session):
    runtime, service, pair, pusher, native = session
    user = pair.user()
    runtime.voice_sources.append(user, CONNECT, policy=HOST_PUBLIC)
    await user.push_context_frame()
    await spoken(runtime, user, "Hello, Mortimer!")
    await spoken(runtime, user, "PRIVATE_UNLABELED_CANARY")
    assert pusher.push.await_args.args[0].text == PRIVATE_REPLY
    await spoken(runtime, user, "What is 17 plus 6?")
    assert len(native.requests) == 3
    assert [args["messages"][-1]["content"] for _, args in native.requests] == [
        CONNECT, "Hello, Mortimer!", "What is 17 plus 6?"]
    assert "PRIVATE_" not in repr(native.requests)
    assert runtime.settings.jarvis_user_name not in str(native.requests[0][1]["messages"])
    assert runtime.foreground_requests.sequence == 2
    assert all(req.data_policy.level == "approved_external" for req, _ in native.requests)
    await service.cleanup()


async def test_private_source_stays_protected_on_later_public_turn(session):
    runtime, service, pair, _, native = session
    user = pair.user()
    note = runtime.voice_sources.append(user, "PRIVATE_CONTINUATION_CANARY",
                                       policy=DataPolicy("local_only", "private tool"))
    await user.push_context_frame()
    user.context.set_messages([m for m in user.context.get_messages() if m is not note])
    await spoken(runtime, user, "Hello.")
    assert native.requests == []
    assert runtime.voice_sources.policy_for_context(user.context).level == "local_only"
    notices = [call.args[0] for call in service.push_frame.await_args_list
               if isinstance(call.args[0], TTSSpeakFrame)]
    assert len(notices) == 2 and all(n.text == PRIVATE_REPLY for n in notices)
    await service.cleanup()


async def test_typed_public_private_approval_and_unknown_injection(session, monkeypatch):
    runtime, service, pair, pusher, native = session
    runtime.alive = True
    async def confirm(frame):
        from pipecat.frames.frames import InterruptionFrame
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)
    pusher.push.side_effect = confirm
    persist = Mock()
    monkeypatch.setattr(bot, "_persist", persist)
    assert await bot.start_typed_turn(runtime, pusher, pair, "Hello!", "typed:one")
    assert await bot.start_typed_turn(runtime, pusher, pair, "PRIVATE_TYPED_CANARY", "typed:two")
    assert not await bot.start_typed_turn(runtime, pusher, pair, "Hello!", "approval:three")
    assert len(native.requests) == 1
    assert "PRIVATE_" not in repr(native.requests)
    assert "PRIVATE_" not in repr(persist.call_args_list)
    pair.user().add_messages([{"role": "user", "content": "Hello!", "data_policy": "approved_external"}])
    await pair.user().push_context_frame()
    assert len(native.requests) == 1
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
    runtime.voice_sources.append(pair.user(), "PRIVATE_PRIOR_SESSION")
    await pair.user().push_context_frame()
    assert not native.requests
    fresh = bot.Runtime(settings=runtime.settings, registry=None, session_id="new-session")
    _, service, new_pair, _ = bot.build_pipeline(wiring.FakeTransport(), fresh, pusher)
    service.push_frame = AsyncMock()
    service.push_error = AsyncMock()
    fresh.voice_sources.append(new_pair.user(), CONNECT, policy=HOST_PUBLIC)
    await service.process_frame(LLMContextFrame(new_pair.user().context), DOWN)
    assert len(native.requests) == 1
    assert "PRIVATE_" not in repr(native.requests)
    assert fresh.voice_sources is not runtime.voice_sources
    assert runtime.voice_sources.policy_for_context(pair.user().context).level == "confidential"
    await old_service.cleanup()
    await service.cleanup()


async def test_roadmap_guidance_and_next_question_reach_recording_route(session):
    runtime, service, pair, _, native = session
    await spoken(runtime, pair.user(), "Show the roadmap.")
    await spoken(runtime, pair.user(), "What is seven times six?")
    assert len(native.requests) == 2
    assert "PRIVATE_" not in repr(native.requests)
    assert "Show the roadmap." in str(native.requests[0][1]["messages"])
    assert native.requests[-1][1]["messages"][-1]["content"] == "What is seven times six?"
    await service.cleanup()
