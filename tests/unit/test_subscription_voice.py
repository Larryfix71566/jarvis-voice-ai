"""Synthetic voice/native integration; no provider subprocess or credentials."""
import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    LLMContextFrame, LLMTextFrame, LLMFullResponseStartFrame, LLMFullResponseEndFrame,
    InterruptionFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection

from jarvis.bot import subscription_llm as voice
from jarvis.model_routing import AccessRoute, ResolvedModelRoute, ModelRouteError
from jarvis.privacy_policy import DataPolicy


def route():
    return ResolvedModelRoute(
        "voice_supervisor", "claude-sonnet-5-5", "claude-sonnet-5-5", "anthropic",
        "subscription://claude", AccessRoute("subscription", "subscription_runtime",
        "subscription", None, "approved_external", capabilities=("text", "tools")),
        None, "anthropic/claude-sonnet-5-5",
    )


def context():
    return LLMContext(messages=[{"role": "system", "content": "Synthetic test only."},
                                {"role": "user", "content": "Read the synthetic clock."}],
        tools=ToolsSchema(standard_tools=[FunctionSchema(
            name="fixture_clock", description="Return synthetic time", properties={}, required=[])]))


class Native:
    def __init__(self, *, tool=False, wait=False, fail=False):
        self.tool, self.wait, self.fail = tool, wait, fail
        self.requests = []
        self.closed = []
        self.started = asyncio.Event()
        self.cancelled = False

    async def execute_request(self, request, resolved, args):
        self.requests.append((request, copy.deepcopy(args)))
        self.started.set()
        if self.wait:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        if self.fail:
            raise RuntimeError("PRIVATE_PROVIDER_ERROR_CANARY")
        calls = []
        if self.tool and len(self.requests) == 1:
            calls = [SimpleNamespace(id="fixture-call", type="function",
                function=SimpleNamespace(name="fixture_clock", arguments="{}"),
                model_extra={"mortimer_parent_id": request.parent_request_id,
                             "mortimer_task_id": request.task_id})]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="Checking." if calls else "Synthetic clock says noon.",
            tool_calls=calls, model_extra={}))], usage=None)

    async def close_request(self, parent):
        self.closed.append(parent)


@pytest.fixture
def setup(monkeypatch, fresh_db):
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "0")
    no_api = Mock(side_effect=AssertionError("API client created"))
    monkeypatch.setattr("openai.AsyncOpenAI", no_api)

    def build(native, *, classified=True):
        monkeypatch.setattr(voice, "make_route_client", lambda _: native)
        service = voice.SubscriptionVoiceLLMService(resolved=route(),
            enable_direct_mode=True,
            policy_for_context=(lambda _: DataPolicy("approved_external", "synthetic-fixture"))
            if classified else None)
        service.register_function("fixture_clock", AsyncMock())
        service.push_frame = AsyncMock()
        service.push_error = AsyncMock()
        service.run_function_calls = AsyncMock()
        return service
    yield build
    no_api.assert_not_called()


@pytest.mark.asyncio
async def test_actual_frame_boundary_publishes_buffered_speech_without_api(setup):
    native = Native()
    service = setup(native)
    await service.process_frame(LLMContextFrame(context()), FrameDirection.DOWNSTREAM)
    frames = [call.args[0] for call in service.push_frame.await_args_list]
    assert [type(frame) for frame in frames] == [
        LLMFullResponseStartFrame, LLMTextFrame, LLMFullResponseEndFrame]
    assert frames[1].text == "Synthetic clock says noon."
    assert native.requests[0][1].get("stream") is None
    assert native.closed == [native.requests[0][0].parent_request_id]
    service.push_error.assert_not_awaited()


@pytest.mark.asyncio
async def test_usage_is_recorded_once_with_subscription_attribution(setup, monkeypatch):
    recorded = Mock()
    monkeypatch.setattr(voice, "record_execution_result", recorded)
    service = setup(Native())
    await service._process_context(context())
    recorded.assert_called_once()
    result = recorded.call_args.args[1]
    assert result.route == "subscription" and result.billing == "subscription"
    assert result.prompt_tokens is None and result.completion_tokens is None


@pytest.mark.asyncio
async def test_real_pipecat_dispatcher_executes_only_registered_mortimer_handler(setup):
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.processors.frame_processor import FrameProcessorSetup
    from pipecat.utils.asyncio.task_manager import TaskManager, TaskManagerParams
    from pipecat.frames.frames import FunctionCallResultFrame, CancelFrame
    native = Native(tool=True)
    service = setup(native)
    manager = TaskManager()
    manager.setup(TaskManagerParams(loop=asyncio.get_running_loop()))
    await service.setup(FrameProcessorSetup(clock=SystemClock(), task_manager=manager,
                                           pipeline_worker=SimpleNamespace(app_resources={})))
    finished = asyncio.Event()
    calls = []
    async def handler(params):
        calls.append(params.arguments)
        await params.result_callback("noon")
        finished.set()
    service.register_function("fixture_clock", handler)
    service.run_function_calls = voice.SubscriptionVoiceLLMService.run_function_calls.__get__(service)
    try:
        await service._process_context(context())
        await asyncio.wait_for(finished.wait(), 2)
        assert calls == [{}]
        results = [call.args[0] for call in service.push_frame.await_args_list
                   if isinstance(call.args[0], FunctionCallResultFrame)]
        assert results and all(result.result == "noon" for result in results)
    finally:
        await service.cancel(CancelFrame())
        await service.cleanup()


@pytest.mark.asyncio
async def test_tool_continuation_preserves_native_parent_and_uses_pipecat_handlers(setup):
    native = Native(tool=True)
    service = setup(native)
    ctx = context()
    await service._process_context(ctx)
    dispatched = service.run_function_calls.await_args.args[0]
    assert len(dispatched) == 1 and dispatched[0].function_name == "fixture_clock"
    assistant = copy.deepcopy(service._pending_assistant)
    for call in assistant["tool_calls"]:
        call.pop("mortimer_parent_id")
        call.pop("mortimer_task_id")
    ctx.add_message(assistant)
    ctx.add_message({"role": "tool", "tool_call_id": "fixture-call", "content": "noon"})
    await service._process_context(ctx)
    first, second = native.requests
    assert first[0].parent_request_id == second[0].parent_request_id
    assert first[0].task_id != second[0].task_id
    bound = second[1]["messages"][-2]["tool_calls"][0]
    assert bound["mortimer_task_id"] == first[0].task_id
    assert second[1]["messages"][-1]["name"] == "fixture_clock"
    assert service._parent_id is None
    # A later real user turn starts a fresh native session. Old completed
    # tool events become clearly labeled history, not fresh executable calls.
    ctx.add_message({"role": "assistant", "content": "Synthetic clock says noon."})
    ctx.add_message({"role": "user", "content": "Repeat the synthetic answer."})
    await service._process_context(ctx)
    third = native.requests[2]
    assert third[0].parent_request_id != first[0].parent_request_id
    assert not any(message.get("tool_calls") or message["role"] == "tool"
                   for message in third[1]["messages"])
    assert "Retrospective Mortimer tool record" in third[1]["messages"][2]["content"]
    assert ctx.get_messages()[2]["tool_calls"][0].get("mortimer_parent_id") is None


@pytest.mark.asyncio
async def test_images_and_unregistered_tools_refuse_before_native_client(setup):
    native = Native()
    service = setup(native)
    ctx = context()
    service.unregister_function("fixture_clock")
    with pytest.raises(voice.SubscriptionCapabilityError):
        await service._process_context(ctx)
    service.register_function("fixture_clock", AsyncMock())
    ctx.add_message({"role": "user", "content": [{"type": "image_url",
                    "image_url": {"url": "data:image/png;base64,c3ludGhldGlj"}}]})
    with pytest.raises(ValueError):
        await service._process_context(ctx)
    assert not native.requests


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["foreign_id", "changed_arguments", "missing_result", "changed_prefix"])
async def test_foreign_or_mutated_continuation_cannot_resume_native_session(setup, mutation):
    native = Native(tool=True)
    service = setup(native)
    ctx = context()
    await service._process_context(ctx)
    assistant = copy.deepcopy(service._pending_assistant)
    if mutation == "foreign_id":
        assistant["tool_calls"][0]["id"] = "foreign"
    if mutation == "changed_arguments":
        assistant["tool_calls"][0]["function"]["arguments"] = '{"extra":true}'
    ctx.add_message(assistant)
    if mutation != "missing_result":
        ctx.add_message({"role": "tool", "tool_call_id": "fixture-call", "content": "noon"})
    if mutation == "changed_prefix":
        ctx.get_messages()[0]["content"] = "changed"
    with pytest.raises(voice.SubscriptionCapabilityError):
        await service._process_context(ctx)
    assert len(native.requests) == 1
    await service._close_turn()


@pytest.mark.asyncio
async def test_unclassified_context_and_private_tool_results_refuse_before_transmission(setup):
    native = Native(tool=True)
    service = setup(native, classified=False)
    with pytest.raises(ModelRouteError):
        await service._process_context(context())
    assert not native.requests
    service = setup(native)
    ctx = context()
    await service._process_context(ctx)
    service.policy_for_context = lambda _: DataPolicy("confidential", "synthetic-private-result")
    with pytest.raises(ModelRouteError):
        await service._process_context(ctx)
    assert len(native.requests) == 1
    await service._close_turn()


@pytest.mark.asyncio
async def test_interruption_drains_inference_and_emits_no_late_speech(setup):
    native = Native(wait=True)
    service = setup(native)
    task = asyncio.create_task(service._process_context(context()))
    await asyncio.wait_for(native.started.wait(), 2)
    await service.process_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert native.cancelled and native.closed
    assert all(not isinstance(call.args[0], LLMTextFrame)
               for call in service.push_frame.await_args_list)


@pytest.mark.asyncio
async def test_error_is_payload_free_and_never_falls_back(setup, caplog):
    native = Native(fail=True)
    service = setup(native)
    with caplog.at_level("WARNING", logger=voice.__name__):
        await service.process_frame(LLMContextFrame(context()), FrameDirection.DOWNSTREAM)
    assert service.push_error.await_args.kwargs == {
        "error_msg": "Subscription voice request unavailable"}
    assert native.closed
    assert "voice_request_failed error=RuntimeError" in caplog.text
    assert "detail=(withheld)" in caplog.text
    assert "PRIVATE_PROVIDER_ERROR_CANARY" not in caplog.text


@pytest.mark.asyncio
async def test_refusal_before_transmission_is_logged_with_its_reason(setup, caplog):
    native = Native()
    service = setup(native, classified=False)
    with caplog.at_level("WARNING", logger=voice.__name__):
        await service.process_frame(LLMContextFrame(context()), FrameDirection.DOWNSTREAM)
    assert not native.requests
    assert "voice_request_failed error=ModelRouteError" in caplog.text
    assert "requires 'confidential'" in caplog.text
    assert "Read the synthetic clock" not in caplog.text


@pytest.mark.asyncio
async def test_runtime_failure_logs_category_message_and_cause_types(setup, caplog):
    native = Native()

    async def refuse(request, resolved, args):
        try:
            raise OSError("PRIVATE_PATH_CANARY")
        except OSError as exc:
            raise voice.SubscriptionCapabilityError(
                "Claude native tool capability receipt does not match") from exc
    native.execute_request = refuse
    service = setup(native)
    with caplog.at_level("WARNING", logger=voice.__name__):
        await service.process_frame(LLMContextFrame(context()), FrameDirection.DOWNSTREAM)
    line = next(r.getMessage() for r in caplog.records
                if r.getMessage().startswith("voice_request_failed"))
    assert line == ("voice_request_failed error=SubscriptionCapabilityError category=capability "
                    "detail=Claude native tool capability receipt does not match causes=OSError")
    assert "PRIVATE_PATH_CANARY" not in caplog.text


@pytest.mark.asyncio
async def test_unverified_cleanup_blocks_reuse(setup):
    native = Native(tool=True)
    service = setup(native)
    await service._process_context(context())
    native.close_request = AsyncMock(side_effect=RuntimeError("cleanup failed"))
    with pytest.raises(RuntimeError):
        await service._close_turn()
    with pytest.raises(voice.SubscriptionCapabilityError, match="cleanup"):
        await service._process_context(context())
    assert len(native.requests) == 1


def test_codex_or_paid_voice_route_is_not_accepted():
    from dataclasses import replace
    candidate = route()
    for name in ("direct_api", "codex_subscription"):
        with pytest.raises(ModelRouteError):
            voice.SubscriptionVoiceLLMService(resolved=replace(
                candidate, route=replace(candidate.route, name=name)))


@pytest.mark.asyncio
@pytest.mark.parametrize("said", [
    "Pay it from checking account 000123456789 please.",
    "My password: hunter2-synthetic, can you log in?",
    "Use the key sk-ant-SYNTHETICSYNTHETICSYNTHETIC0000 for that.",
])
async def test_account_or_password_details_are_withheld_and_the_turn_still_runs(setup, said):
    native = Native()
    service = setup(native)
    ctx = context()
    ctx.get_messages()[-1]["content"] = said
    await service._process_context(ctx)
    assert len(native.requests) == 1
    sent = repr(native.requests[0])
    for secret in ("000123456789", "hunter2-synthetic", "sk-ant-SYNTHETIC"):
        assert secret not in sent
    assert voice.ACCOUNT_DETAILS_WITHHELD in sent
    assert ctx.get_messages()[-1]["content"] == voice.ACCOUNT_DETAILS_WITHHELD
    await service._close_turn()


@pytest.mark.asyncio
async def test_redaction_does_not_make_confidential_context_public(setup):
    native = Native()
    service = setup(native)
    service.policy_for_context = lambda _: DataPolicy("confidential", "synthetic-memory")
    ctx = context()
    ctx.get_messages()[-1]["content"] = "Pay it from checking account 000123456789 please."
    with pytest.raises(ModelRouteError):
        await service._process_context(ctx)
    assert ctx.get_messages()[-1]["content"] == voice.ACCOUNT_DETAILS_WITHHELD
    assert native.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["public", "retained_memory", "local_input"])
async def test_voice_subscription_enforces_bound_sources_at_dispatch(setup, source):
    from jarvis.memory import classify_memory_context
    from jarvis.voice_sources import VoiceSources, bound_context_type

    public = DataPolicy("approved_external", "synthetic-public")
    sources = VoiceSources()
    retained = source == "retained_memory"
    system = {"role": "system", "content": "Synthetic memory" if retained else "Synthetic greeting"}
    user = {"role": "user", "content": "Good morning"}
    system_policy = classify_memory_context(system["content"]).policy if retained else public
    sources.bind(system, system_policy)
    sources.bind(user, DataPolicy("local_only", "synthetic-user") if source == "local_input" else public)
    ctx = bound_context_type()(sources=sources, messages=[system, user], tools=context().tools)
    native = Native()
    service = setup(native)
    service.sources = sources
    service.policy_for_context = sources.policy_for_context
    await service.process_frame(LLMContextFrame(ctx), FrameDirection.DOWNSTREAM)
    if source == "public":
        assert len(native.requests) == 1
        assert user in native.requests[0][1]["messages"]
        service.push_error.assert_not_awaited()
    else:
        assert native.requests == []
        service.push_error.assert_awaited_once()
    await service._close_turn()


@pytest.mark.asyncio
async def test_spoken_password_value_is_redacted_when_guard_on(setup, monkeypatch):
    from jarvis.sensitive import SPOKEN_CREDENTIAL_PLACEHOLDER
    monkeypatch.setenv("JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED", "1")
    native = Native()
    service = setup(native)
    ctx = context()
    ctx.get_messages()[-1]["content"] = "My wifi password is bluefish42, can you text it to my wife?"
    await service._process_context(ctx)
    sent = repr(native.requests[0])
    assert "bluefish42" not in sent
    assert SPOKEN_CREDENTIAL_PLACEHOLDER in sent
    assert "can you text it to my wife" in sent
    assert "bluefish42" not in ctx.get_messages()[-1]["content"]
    await service._close_turn()


@pytest.mark.asyncio
async def test_pending_pin_reply_is_redacted_when_guard_on(setup, monkeypatch):
    monkeypatch.setenv("JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED", "1")
    native = Native()
    service = setup(native)
    ctx = context()
    ctx.get_messages()[-1]["content"] = "unlock the door"
    ctx.add_message({"role": "assistant", "content": "What's the PIN?"})
    ctx.add_message({"role": "user", "content": "4729"})
    await service._process_context(ctx)
    assert "4729" not in repr(native.requests[0])
    await service._close_turn()


@pytest.mark.asyncio
async def test_spoken_password_sent_unchanged_when_guard_off(setup, monkeypatch):
    monkeypatch.delenv("JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED", raising=False)
    native = Native()
    service = setup(native)
    ctx = context()
    ctx.get_messages()[-1]["content"] = "My wifi password is bluefish42, can you text it to my wife?"
    await service._process_context(ctx)
    assert "bluefish42" in repr(native.requests[0])
    await service._close_turn()


def production_menu_context():
    """The deployed voice menu with every switch on (pipeline.py builds it so)."""
    from jarvis.agents.delegate import build_delegate_tool
    from jarvis.bot.tool_schemas import supervisor_tool_schemas
    agents = {name: SimpleNamespace(name=name, display_name=name.title(), description="Synthetic agent.")
              for name in ("developer", "researcher", "scheduler", "librarian")}
    delegate, _ = build_delegate_tool(agents, on_event=None)
    schemas = supervisor_tool_schemas(
        delegate, ui_control=True, screen=True, clipboard=True, command_console=True,
        shared_content=True, status=True, progress=True, follow_up=True, weather=True, brief=True)
    tools = [FunctionSchema(name=s["function"]["name"], description=s["function"]["description"],
                            properties=s["function"]["parameters"]["properties"],
                            required=s["function"]["parameters"]["required"]) for s in schemas]
    return LLMContext(messages=[{"role": "system", "content": "Synthetic test only."},
                                {"role": "user", "content": "What is the weather here?"}],
                      tools=ToolsSchema(standard_tools=tools)), [tool.name for tool in tools]


class MenuNative(Native):
    async def execute_request(self, request, resolved, args):
        reply = await super().execute_request(request, resolved, args)
        for call in reply.choices[0].message.tool_calls:
            call.function.name = "local_weather"
        return reply


@pytest.mark.asyncio
async def test_production_voice_menu_reaches_the_native_client_on_every_turn(setup):
    # 2026-11-28: every voice turn on the Mac failed before sending because
    # console_action's description (~3,600 characters) exceeded the old
    # 2,000-character tool-description cap in execute_chat.
    native = MenuNative(tool=True)
    service = setup(native)
    ctx, names = production_menu_context()
    assert "console_action" in names
    for name in names:
        service.register_function(name, AsyncMock())
    await service._process_context(ctx)
    assert len(native.requests) == 1
    assert service.run_function_calls.await_args.args[0][0].function_name == "local_weather"
    assistant = copy.deepcopy(service._pending_assistant)
    for call in assistant["tool_calls"]:
        call.pop("mortimer_parent_id")
        call.pop("mortimer_task_id")
    ctx.add_message(assistant)
    ctx.add_message({"role": "tool", "tool_call_id": "fixture-call", "content": "Sunny, 70F."})
    await service._process_context(ctx)
    assert len(native.requests) == 2
    ctx.add_message({"role": "assistant", "content": "Synthetic clock says noon."})
    ctx.add_message({"role": "user", "content": "And tomorrow?"})
    await service._process_context(ctx)
    assert len(native.requests) == 3
    service.push_error.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_check_failures_name_the_check_in_the_log(setup, caplog):
    from jarvis.model_execution import ModelExecutionInputError
    caplog.set_level("WARNING", logger="jarvis.bot.subscription_llm")
    voice._log_voice_failure(ModelExecutionInputError("tool description is invalid or exceeds quota"))
    assert "detail=tool description is invalid or exceeds quota" in caplog.text


@pytest.mark.asyncio
async def test_failed_request_speaks_the_fixed_failure_line_and_keeps_the_error_frame(setup):
    from pipecat.frames.frames import TTSSpeakFrame
    from jarvis.prompts import VOICE_REQUEST_FAILED_SPOKEN
    native = Native(fail=True)
    service = setup(native)
    await service.process_frame(LLMContextFrame(context()), FrameDirection.DOWNSTREAM)
    spoken = [call.args[0] for call in service.push_frame.await_args_list
              if isinstance(call.args[0], TTSSpeakFrame)]
    assert [frame.text for frame in spoken] == [VOICE_REQUEST_FAILED_SPOKEN]
    assert service.push_error.await_args.kwargs == {
        "error_msg": "Subscription voice request unavailable"}
