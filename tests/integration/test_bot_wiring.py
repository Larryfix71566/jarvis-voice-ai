"""Bot pipeline wiring tests (plan Phase 4 Tests).

Constructs the pipeline with mocked transport/STT/LLM and asserts:
- processor order is exactly the locked Phase 4 order,
- delegate_task, set_voice, and remember (reliable-memory plan D6) are the
  functions registered on the LLM service,
- transcript logging writes conversations rows for both roles (user side via
  the D-007 task observer, assistant side via the TranscriptLogger processor).
"""

import asyncio
import json
import logging
import re
from types import SimpleNamespace

import pytest
from pipecat.processors.frame_processor import FrameProcessor

import jarvis.bot.pipeline as bp
from jarvis.bot.pipeline import (
    Runtime,
    bot_event_log,
    build_pipeline,
)
from jarvis.bot.local_tts import LocalSpeechTTSService as RealLocalSpeechTTSService
from jarvis.bot.transcript_log import TranscriptLogger


class FakeTransport:
    def __init__(self):
        self.sent = []  # app messages sent via output().send_message

    def input(self):
        return "TRANSPORT_INPUT"

    def output(self):
        sent = self.sent

        class Out(str):  # str so processor-order assertions still work
            async def send_message(self, frame):
                sent.append(frame.message)

        return Out("TRANSPORT_OUTPUT")

    def event_handler(self, name):
        def deco(fn):
            return fn
        return deco


class FakeSTT(FrameProcessor):
    class Settings:
        def __init__(self, model):
            self.model = model

    def __init__(self, api_key, settings, **kwargs):
        super().__init__()
        self.api_key = api_key
        self.settings = settings


class FakeLLM:
    """Stands in for SubscriptionVoiceLLMService (same keyword constructor)."""

    def __init__(self, *args, resolved=None, sources=None, session_id=None, **kwargs):
        self.resolved = resolved
        self.sources = sources
        self.session_id = session_id
        self.kwargs = kwargs
        self.functions = {}

    def register_function(self, name, handler):
        self.functions[name] = handler


class FakeTTS:
    """Stands in for LocalSpeechTTSService (same keyword constructor)."""

    def __init__(self, *, base_url, voice, fallback_voice=None,
                 engine_label="Kokoro", text_filters=None):
        self.base_url = base_url
        self.voice = voice
        self.fallback_voice = fallback_voice
        self.engine_label = engine_label
        # S9: the real service takes text_filters (a TTSService kwarg); the
        # fake must accept it or every pipeline build in this file raises
        # TypeError.
        self.text_filters = list(text_filters or [])


class FakePipeline:
    """Captures the processor list in order."""

    def __init__(self, processors):
        self.processors = list(processors)


def test_connection_greeting_keeps_memory_maintenance_silent():
    """The public greeting excludes the local queue, name and clock."""
    note = bp.CONNECT
    assert note == "[system] A listener just connected. Give a short greeting without using a name."
    assert "memory" not in note.lower()
    assert "review" not in note.lower()


@pytest.mark.parametrize(("event", "expected"), [
    ({"type": "delegate_start", "display_name": "PRIVATE_AGENT_CANARY",
      "task": "PRIVATE_TASK_CANARY"}, "delegate_start"),
    ({"type": "agent_tool", "display_name": "PRIVATE_AGENT_CANARY",
      "tool": "PRIVATE_TOOL_CANARY"}, "agent_tool"),
    ({"type": "delegate_done", "display_name": "PRIVATE_AGENT_CANARY"},
     "agent_done"),
])
def test_agent_progress_stdout_omits_content_and_names(event, expected, capsys):
    bot_event_log(event)

    output = capsys.readouterr().out
    assert f"[AGENT] {expected}" in output
    assert "PRIVATE_AGENT_CANARY" not in output
    assert "PRIVATE_TASK_CANARY" not in output
    assert "PRIVATE_TOOL_CANARY" not in output


@pytest.mark.parametrize(("kind", "event_name"), [
    ("inventory", "console_inventory_rejected"),
    ("request", "console_request_rejected"),
])
def test_console_validation_log_omits_rejected_values(kind, event_name, caplog):
    exception = ValueError(
        "PRIVATE_REQUEST_CANARY PRIVATE_ID_CANARY /Users/private/path")

    bp._log_console_validation_failure(kind, exception)

    assert event_name in caplog.text
    assert "PRIVATE_REQUEST_CANARY" not in caplog.text
    assert "PRIVATE_ID_CANARY" not in caplog.text
    assert "/Users/private/path" not in caplog.text


def test_invalid_console_inventory_is_not_applied_or_logged(caplog):
    from jarvis.bot.console_protocol import validate_inventory
    from jarvis.bot.console_session import ConsoleSession

    session = ConsoleSession()
    canary = "PRIVATE_INVENTORY_CANARY"
    message = {
        "type": "console/inventory", "version": 1,
        "session_id": session.session_id, "generation": session.generation,
        "revision": 4, "data": {}, canary: "/Users/private/path",
    }

    try:
        snapshot = validate_inventory(
            message, session_id=session.session_id, generation=session.generation,
        )
        session.update_inventory(snapshot["data"])
    except ValueError as exc:
        bp._log_console_validation_failure("inventory", exc)

    assert session.inventory is None
    assert "console_inventory_rejected" in caplog.text
    assert canary not in caplog.text
    assert "/Users/private/path" not in caplog.text


def test_invalid_console_request_never_dispatches_or_exposes_input(caplog):
    from jarvis.bot.console_session import ConsoleSession

    session = ConsoleSession()
    dispatched = []
    canary = "PRIVATE_REQUEST_FIELD_CANARY"
    message = {
        "type": "console/request", "version": 1,
        "session_id": session.session_id, "generation": session.generation,
        "request_id": "f610300a-a237-4c47-a4d9-1a57f48dcab2",
        "revision": 0, "action": "help", "args": {}, canary: "private",
    }

    result = session.accept(
        message, inventory=lambda: {},
        apply=lambda request: dispatched.append(request) or ("ok", "applied"),
    )

    assert result["status"] == "error"
    assert result["code"] == "invalid_request"
    assert dispatched == []
    assert canary not in result["summary"]
    assert canary not in caplog.text


@pytest.mark.parametrize(("message_type", "event_name"), [
    ("voice/set", "voice_set_received"),
    ("ui/noop", "ui_noop_received"),
])
def test_client_app_message_log_uses_bounded_events(
    message_type, event_name, capsys,
):
    bp._log_client_app_message_received(message_type)

    output = capsys.readouterr().out
    assert f"[appmsg] {event_name}" in output
    assert message_type not in output


def test_unknown_client_app_message_log_type_is_ignored(capsys):
    bp._log_client_app_message_received("PRIVATE_CLIENT_VALUE_CANARY_2121")

    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("event", [
    "runlog_prune_failed", "council_prune_failed",
    "runlog_reconcile_orphaned_failed", "key_health_probe_start_failed",
    "screen_prune_failed", "memory_sweep_start_failed",
    "memory_extraction_failed", "memory_admission_teardown_failed",
    "memory_automation_teardown_failed", "kb_digest_failed",
    "stt_ledger_row_failed",
])
def test_best_effort_logs_omit_exception_content(caplog, event):
    canary = "PRIVATE_CANARY_best_effort_exception_7ca1"
    bp._log_best_effort_failure(event, RuntimeError(canary), session_id="session-fixture")
    assert canary not in caplog.text
    assert f"{event} session=session-fixture error_type=RuntimeError" in caplog.text


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "wiring.db"))
    from jarvis.db import run_migrations
    run_migrations()
    settings = SimpleNamespace(
        deepgram_api_key="dg",
        openai_api_key="sk",
        openai_base_url="http://llm",
        openai_model="m",
        jarvis_name="Jarvis",
        jarvis_user_name="Boss",
        jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_max_parallel_delegations=3,
    )
    return Runtime(settings=settings, registry=None, session_id="test-session")


@pytest.fixture
def fakes(monkeypatch):
    monkeypatch.setattr(bp, "DeepgramFluxSTTService", FakeSTT)
    monkeypatch.setenv("JARVIS_MODEL_ROUTING_ENABLED", "1")
    monkeypatch.setenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", "1")
    monkeypatch.setattr(
        "jarvis.bot.subscription_llm.SubscriptionVoiceLLMService", FakeLLM)
    # providers.build_tts imports the class from this module when it builds.
    monkeypatch.setattr("jarvis.bot.local_tts.LocalSpeechTTSService", FakeTTS)
    monkeypatch.setattr(bp, "Pipeline", FakePipeline)
    monkeypatch.setattr(bp, "VADProcessor", FakeVAD)
    monkeypatch.setattr(bp, "load_sub_agents",
                        lambda settings, registry: _fake_sub_agents())


class FakeVAD:
    def __init__(self, vad_analyzer):
        self.vad_analyzer = vad_analyzer


def _fake_sub_agents():
    from tests.unit.test_orchestrator import FakeSubAgent
    return {n: FakeSubAgent(n)
            for n in ("scheduler", "librarian", "analyst", "systems")}


def test_pipeline_processor_order_locked(runtime, fakes):
    pipeline, llm, aggregators, pusher = build_pipeline(FakeTransport(), runtime)
    kinds = []
    for p in pipeline.processors:
        if isinstance(p, str):
            kinds.append(p)
        elif isinstance(p, FakeVAD):
            kinds.append("VAD")
        elif isinstance(p, FakeSTT):
            kinds.append("STT")
        elif isinstance(p, FakeLLM):
            kinds.append("LLM")
        elif isinstance(p, TranscriptLogger):
            kinds.append("TRANSCRIPT")
        elif isinstance(p, FakeTTS):
            kinds.append("TTS")
        else:  # context aggregators user()/assistant()
            kinds.append(type(p).__name__)
    # Locked Phase 5 order: input -> VAD -> STT -> user -> LLM -> transcript
    # -> TTS -> output -> assistant, plus WS-34 C7-py's BareYesGate (contract
    # 3.10: after STT, before the user aggregator; present because the
    # approvals flag defaults on), plus MORTIMER_VOICE_WORKFLOWS_PLAN.md
    # D5/D6: the voice-workflow injector right before the LLM and the reply
    # guard right after it, so nothing reaches the transcript or TTS unchecked.
    # WS-17 minimizes completed weather delegation context before workflow
    # injection; it must not sit after the LLM or mutate the audio stages.
    assert kinds == [
        "TRANSPORT_INPUT", "VAD", "STT", "BareYesGate", "OrdinaryUserAggregator",
        "WeatherContextMinimizer", "VoiceWorkflowInjector", "LLM", "ReplyGuard",
        "TRANSCRIPT", "TTS", "TRANSPORT_OUTPUT", "LLMAssistantAggregator",
    ]


def test_websocket_case_puts_the_client_message_processor_right_after_input(runtime, fakes):
    """Native-audio transport plan §3.2 findings: on the WebSocket
    transport client app messages arrive as InputTransportMessageFrame, so
    run_session hands build_pipeline a ClientMessageProcessor and it sits
    directly after transport.input(); the locked order is otherwise
    unchanged. The WebRTC case passes None (the test above)."""
    from jarvis.bot.ws_transport import ClientMessageProcessor

    processor = ClientMessageProcessor()
    pipeline, _llm, _aggregators, _pusher = build_pipeline(
        FakeTransport(), runtime, client_messages=processor)
    assert pipeline.processors[0] == "TRANSPORT_INPUT"
    assert pipeline.processors[1] is processor
    assert isinstance(pipeline.processors[2], FakeVAD)
    assert len(pipeline.processors) == 14   # the order above plus this processor


def test_pipeline_refuses_to_build_without_subscription_text_flag(
        runtime, fakes, monkeypatch):
    from jarvis.provider_access import ProviderAccessError
    monkeypatch.delenv("JARVIS_SUBSCRIPTION_TEXT_ENABLED", raising=False)
    with pytest.raises(ProviderAccessError):
        build_pipeline(FakeTransport(), runtime)


def test_flux_never_interrupts_on_its_own(runtime, fakes, monkeypatch):
    """2026-08-22: should_interrupt must stay False. True made Flux
    broadcast an interruption on every VAD-level StartOfTurn — before any
    transcript or speaker score existed — so the TV kept killing in-flight
    replies while the speaker gate correctly dropped its transcripts.
    Interruption duty belongs solely to the (speaker-verified) user-turn-
    start strategy on the aggregator."""
    captured = {}

    class InterruptCheckingSTT(FakeSTT):
        def __init__(self, api_key, settings, should_interrupt=None):
            super().__init__(api_key, settings)
            captured["should_interrupt"] = should_interrupt

    monkeypatch.setattr(bp, "DeepgramFluxSTTService", InterruptCheckingSTT)
    build_pipeline(FakeTransport(), runtime)
    assert captured["should_interrupt"] is False


def test_session_prompt_knows_the_user_and_blanks_account_numbers(runtime, fakes, monkeypatch, caplog):
    """Larry, 2026-12-22: only account details stay local, so his name,
    timezone and remembered facts are in the prompt again."""
    import logging

    monkeypatch.setattr("jarvis.memory.render_memory_context", lambda conn=None, *, stats=None:
                        "Prefers window seats. Checking account number 000123456789.")
    with caplog.at_level(logging.INFO, logger="jarvis.bot.pipeline"):
        _, _, aggs, _ = build_pipeline(FakeTransport(), runtime)
    prompt = _system_prompt_of(aggs)
    assert runtime.settings.jarvis_user_name in prompt
    assert runtime.settings.jarvis_timezone in prompt
    assert "Prefers window seats." in prompt
    assert "000123456789" not in prompt
    # Labelled confidential, so no route but the Claude subscription carries it.
    assert runtime.voice_sources.policy_for_context(aggs.user().context).level == "confidential"
    assert any(r.msg.startswith("memory_context_rendered") for r in caplog.records)


def test_six_functions_registered(runtime, fakes):
    # remember (memory plan D6), ui_control (MORTIMER_VOICE_UI_PLAN.md U1),
    # show_commands/clear_clipboard/read_clipboard (HANDOFF_LOOP H3/H4 —
    # the handoff loop: show a command, Larry runs it, read the output back),
    # console_action (registered because the Command Console flag defaults on, 02e5eaf)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(llm.functions) == [
        "clear_clipboard", "console_action", "cost_summary", "daily_brief", "delegate_task", "follow_up", "list_screens",
        "local_weather", "model_route",
        "progress_updates", "read_clipboard", "remember", "set_voice", "show_commands",
        "system_status", "ui_control", "view_screen",
    ]
    assert llm.resolved.workload == "voice_supervisor"
    assert llm.resolved.route.name == "subscription"
    assert llm.session_id == "test-session"


def test_brief_kill_switch_unregisters_tool_and_swaps_the_addendum(runtime, fakes, monkeypatch):
    """WS-13 P3m: JARVIS_BRIEF_ENABLED=false removes daily_brief from the
    registered functions and the menu, and the prompt then says mail is not
    connected instead of describing the tool."""
    from jarvis.prompts import BRIEF_ADDENDUM, MAIL_UNAVAILABLE_ADDENDUM

    monkeypatch.delenv("JARVIS_BRIEF_ENABLED", raising=False)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "daily_brief" in llm.functions
    assert BRIEF_ADDENDUM in _system_prompt_of(aggregators)
    assert MAIL_UNAVAILABLE_ADDENDUM not in _system_prompt_of(aggregators)
    monkeypatch.setenv("JARVIS_BRIEF_ENABLED", "false")
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "daily_brief" not in llm.functions
    assert BRIEF_ADDENDUM not in _system_prompt_of(aggregators)
    assert MAIL_UNAVAILABLE_ADDENDUM in _system_prompt_of(aggregators)


def test_ui_control_kill_switch_unregisters_tool(runtime, fakes, monkeypatch):
    """U6: JARVIS_UI_CONTROL_ENABLED=false removes the tool from both the
    registered functions and the schema list — the Supervisor cannot call
    what it cannot see."""
    monkeypatch.setenv("JARVIS_UI_CONTROL_ENABLED", "false")
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(llm.functions) == [
        "clear_clipboard", "console_action", "cost_summary", "daily_brief", "delegate_task", "follow_up", "list_screens",
        "local_weather", "model_route",
        "progress_updates", "read_clipboard", "remember", "set_voice", "show_commands",
        "system_status", "view_screen",
    ]


def test_status_kill_switch_unregisters_tool(runtime, fakes, monkeypatch):
    """Status spec T2.5 / R9: JARVIS_STATUS_TOOLS_ENABLED=false removes
    system_status from the registered functions, the schema list and the
    prompt addendum — off means absent."""
    from jarvis.prompts import STATUS_ADDENDUM

    monkeypatch.setenv("JARVIS_STATUS_TOOLS_ENABLED", "false")
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(llm.functions) == [
        "clear_clipboard", "console_action", "cost_summary", "daily_brief", "delegate_task", "follow_up", "list_screens",
        "local_weather", "model_route",
        "progress_updates", "read_clipboard", "remember", "set_voice", "show_commands",
        "ui_control", "view_screen",
    ]
    assert STATUS_ADDENDUM not in _system_prompt_of(aggregators)


def test_status_tool_ships_with_its_addendum(runtime, fakes, monkeypatch):
    from jarvis.prompts import STATUS_ADDENDUM

    monkeypatch.delenv("JARVIS_STATUS_TOOLS_ENABLED", raising=False)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "system_status" in llm.functions
    assert STATUS_ADDENDUM in _system_prompt_of(aggregators)


def test_screen_vision_kill_switch_unregisters_tools(runtime, fakes, monkeypatch):
    """V4: JARVIS_SCREEN_ENABLED=false removes view_screen/list_screens
    from both the registered functions and the schema list."""
    monkeypatch.setenv("JARVIS_SCREEN_ENABLED", "false")
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    assert sorted(llm.functions) == [
        "clear_clipboard", "console_action", "cost_summary", "daily_brief", "delegate_task", "follow_up", "local_weather", "model_route",
        "progress_updates", "read_clipboard", "remember", "set_voice", "show_commands",
        "system_status", "ui_control",
    ]


def test_local_weather_ships_with_its_addendum_and_schema(runtime, fakes):
    """WS-15: local_weather is always registered (W8: no new kill switch),
    listed last in the menu, and described by WEATHER_ADDENDUM."""
    from jarvis.prompts import WEATHER_ADDENDUM

    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert "local_weather" in llm.functions
    assert WEATHER_ADDENDUM in _system_prompt_of(aggregators)


@pytest.mark.parametrize("env, tool, addendum_name", [
    ("JARVIS_PROGRESS_UPDATES_ENABLED", "progress_updates", "PROGRESS_ADDENDUM"),
    ("JARVIS_FOLLOW_UPS_ENABLED", "follow_up", "FOLLOW_UP_ADDENDUM"),
])
def test_timing_tool_kill_switches(runtime, fakes, monkeypatch, env, tool, addendum_name):
    """W12 (MORTIMER_VOICE_WORKFLOWS_PLAN.md Phase 4): each timing tool is
    registered, listed and described together, and its switch removes all
    three."""
    import jarvis.prompts as prompts

    addendum = getattr(prompts, addendum_name)
    monkeypatch.delenv(env, raising=False)
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert tool in llm.functions
    assert addendum in _system_prompt_of(aggregators)
    monkeypatch.setenv(env, "false")
    _, llm, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert tool not in llm.functions
    assert addendum not in _system_prompt_of(aggregators)


def _system_prompt_of(aggregators) -> str:
    """The system message the pipeline actually built, however the
    installed pipecat exposes its context."""
    ctx = getattr(aggregators.user(), "context", None) or getattr(
        aggregators, "_context", None)
    messages = ctx.get_messages() if hasattr(ctx, "get_messages") else ctx.messages
    return str(messages[0]["content"])


def test_clipboard_kill_switch_unregisters_the_pair(runtime, fakes, monkeypatch):
    """HANDOFF_LOOP H4.5 — JARVIS_CLIPBOARD_ENABLED=false removes the
    clipboard pair. show_commands SURVIVES: putting a command on screen
    instead of speaking it is useful even with the return channel off."""
    monkeypatch.setenv("JARVIS_CLIPBOARD_ENABLED", "false")
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    assert "clear_clipboard" not in llm.functions
    assert "read_clipboard" not in llm.functions
    assert "show_commands" in llm.functions


def test_the_handoff_addendum_ships_only_with_the_tools(runtime, fakes, monkeypatch):
    """Same rule as UI_CONTROL_ADDENDUM: a prompt describing an
    unregistered tool invites hallucinated calls."""
    from jarvis.prompts import HANDOFF_ADDENDUM

    _, _, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert HANDOFF_ADDENDUM in _system_prompt_of(aggregators)

    monkeypatch.setenv("JARVIS_CLIPBOARD_ENABLED", "false")
    _, _, aggregators, _ = build_pipeline(FakeTransport(), runtime)
    assert HANDOFF_ADDENDUM not in _system_prompt_of(aggregators)


async def test_registered_handlers_accept_pipecat_params(runtime, fakes, monkeypatch):
    """D-009: pipecat 1.4 invokes register_function handlers with a single
    FunctionCallParams object and expects the result via result_callback —
    not the locked (arguments dict) -> str contract the jarvis handlers use."""
    transport = FakeTransport()
    _, llm, _, _ = build_pipeline(transport, runtime)

    def voice_current():
        return [m["data"] for m in transport.sent
                if m["data"].get("type") == "voice/current"]

    delivered = []

    class FakeParams:
        def __init__(self, arguments):
            self.arguments = arguments

        async def result_callback(self, result):
            delivered.append(result)

    await llm.functions["delegate_task"](
        FakeParams({"agent_name": "scheduler", "task": "set alarm"}))
    assert delivered == ["done"]

    # 2026-08-25 — this used to hardcode "rachel", and a catalog change
    # failed a test that was never about that voice. The handler contract is
    # what is under test, so pick a voice the catalog actually declares
    # instead of naming one.
    from jarvis.bot import voice_switch
    from jarvis.bot.voice_switch import ServiceVoices, load_voice_catalog

    delivered.clear()
    catalog = load_voice_catalog()
    voice_id = catalog["default"]
    row = next(v for v in catalog["voices"] if v["id"] == voice_id)

    async def offered(base_url, timeout_s=2.0, designed=True):
        # What the local speech service would answer; no network here.
        return ServiceVoices(voices=tuple(v["local_voice"] for v in catalog["voices"]),
                             designed={})

    monkeypatch.setattr(voice_switch, "fetch_service_voices", offered)
    assert voice_current() == []
    await llm.functions["set_voice"](FakeParams({"voice": voice_id}))
    assert delivered and row["label"].split()[0] in delivered[0]
    # Review follow-up 2: the app is told after a switch made by voice, with
    # the message the voice/set path sends, so its picker follows.
    assert voice_current() == [{"type": "voice/current", "voice": voice_id}]
    # The tool went through the session's one switcher (the object
    # run_session's voice/set handler uses too).
    assert runtime.voice_switcher.active_voice == row["local_voice"]
    assert runtime.voice_switcher.current == voice_id

    # With the speech service not answering the tool refuses with the fixed
    # sentence and the voice does not change.
    async def down(base_url, timeout_s=2.0, designed=True):
        return None

    monkeypatch.setattr(voice_switch, "fetch_service_voices", down)
    delivered.clear()
    other = next(v for v in catalog["voices"] if v["id"] != voice_id)
    await llm.functions["set_voice"](FakeParams({"voice": other["id"]}))
    assert delivered == [voice_switch.VOICE_SERVICE_UNREACHABLE_MESSAGE]
    assert runtime.voice_switcher.current == voice_id
    # A refusal changed nothing, so nothing more is announced.
    assert len(voice_current()) == 1


async def test_clipboard_sidecar_exception_text_is_not_logged(
    runtime, fakes, monkeypatch, caplog,
):
    from mcp_servers.mcp_selfedit import logic as selfedit_logic

    def fail_admin_client():
        raise RuntimeError("PRIVATE_CANARY_clipboard_error_4d2a")

    monkeypatch.setattr(selfedit_logic, "AdminClient", fail_admin_client)
    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)

    class FakeParams:
        arguments = {}

        async def result_callback(self, result):
            self.result = result

    params = FakeParams()
    await llm.functions["clear_clipboard"](params)

    assert "PRIVATE_CANARY_clipboard_error_4d2a" not in caplog.text
    assert "error_type=RuntimeError" in caplog.text
    assert "clipboard_sidecar_unreachable path=" not in caplog.text


def test_tts_is_the_local_speech_client_with_no_tts_settings(runtime, fakes):
    """A runtime with no TTS settings at all (a fresh checkout): the local
    speech client, the default Kokoro voice, the default address. The
    starting voice comes from the provider, not from voices.yaml."""
    pipeline, _, _, _ = build_pipeline(FakeTransport(), runtime)
    tts = next(p for p in pipeline.processors if isinstance(p, FakeTTS))
    assert tts.base_url == "http://127.0.0.1:7863"
    assert tts.voice == "bm_daniel"
    assert tts.fallback_voice == "bm_daniel"
    assert tts.engine_label == "Kokoro"
    assert runtime.voice_switcher.active_voice == "bm_daniel"
    assert runtime.voice_switcher.current == "daniel"


def test_designed_provider_starts_on_the_designed_voice(runtime, fakes):
    runtime.settings.jarvis_tts_provider = "designed"
    runtime.settings.jarvis_local_tts_voice = "bm_george"
    pipeline, _, _, _ = build_pipeline(FakeTransport(), runtime)
    tts = next(p for p in pipeline.processors if isinstance(p, FakeTTS))
    assert (tts.voice, tts.fallback_voice) == ("designed:jarvis", "bm_george")
    assert runtime.voice_switcher.current == "jarvis"


def test_a_local_voice_with_no_catalog_entry_is_reported_raw(runtime, fakes):
    runtime.settings.jarvis_tts_provider = "kokoro"
    runtime.settings.jarvis_local_tts_voice = "bf_emma"
    build_pipeline(FakeTransport(), runtime)
    assert runtime.voice_switcher.current == "bf_emma"


def test_removed_tts_provider_refuses_to_build(runtime, fakes):
    from jarvis.bot.providers import TTSConfigError

    runtime.settings.jarvis_tts_provider = "elevenlabs"
    with pytest.raises(TTSConfigError, match="ElevenLabs was removed"):
        build_pipeline(FakeTransport(), runtime)


def test_pipeline_module_has_no_cloud_tts_class():
    assert not [name for name in vars(bp) if "elevenlabs" in name.lower()]


def test_tts_has_markdown_filter(runtime, fakes):
    """MORTIMER_SESSION_MISSES_PLAN.md S9 — the binding half of "no
    markdown in speech": VOICE_ADDENDUM asks, this filter enforces."""
    from pipecat.utils.text.markdown_text_filter import MarkdownTextFilter

    pipeline, _, _, _ = build_pipeline(FakeTransport(), runtime)
    tts = next(p for p in pipeline.processors if isinstance(p, FakeTTS))
    assert any(isinstance(f, MarkdownTextFilter) for f in tts.text_filters)


@pytest.mark.asyncio
async def test_markdown_filter_strips_the_emphasis_that_reached_the_tts():
    """The exact string from logs/bot.log 2026-09-03 13:44:49, and the
    prose that must survive it unchanged. Runs the REAL filter from the
    deployment venv, so a pipecat behaviour change fails here."""
    from pipecat.utils.text.markdown_text_filter import MarkdownTextFilter

    f = MarkdownTextFilter()
    spoken = await f.filter(
        "**Scheduler** handles time, dates, reminders, and calendar planning."
    )
    assert spoken == "Scheduler handles time, dates, reminders, and calendar planning."
    untouched = "It's 93 degrees — high 96, tonight 73. BMW's 1994 plant near Greer."
    assert await f.filter(untouched) == untouched


def test_apple_hearing_takes_the_cloud_recognisers_place(runtime, fakes, monkeypatch):
    """WS-44: same pipeline, nothing cloud built and no speech usage billed."""
    from jarvis.bot.apple_hearing import AppleSpeechSTTService

    monkeypatch.setattr(bp, "DeepgramFluxSTTService",
                        lambda **kw: pytest.fail("built the cloud recogniser"))
    runtime.settings.jarvis_stt_provider = "apple"
    pipeline, _, _, _ = build_pipeline(FakeTransport(), runtime)
    stt = pipeline.processors[2]   # input, VAD, hearing
    assert isinstance(stt, AppleSpeechSTTService)
    assert stt._command[-1] == json.dumps(bp.STT_KEYTERMS)
    assert stt.on_change is not None and stt.on_lost is not None
    assert runtime.cloud_hearing is False


def test_stt_model_is_flux(runtime, fakes):
    pipeline, _, _, _ = build_pipeline(FakeTransport(), runtime)
    stt = next(p for p in pipeline.processors if isinstance(p, FakeSTT))
    assert stt.settings.model == "flux-general-en"
    assert stt.api_key == "dg"


def test_voice_routes_describe_what_the_pipeline_built(runtime, fakes):
    """The app's local/cloud ring. Thinking comes from the real resolved
    voice route (the Claude subscription: cloud). The fake speech services
    are not ones the bot knows, so they are reported as unknown, not guessed."""
    assert runtime.voice_routes is None
    build_pipeline(FakeTransport(), runtime)
    routes = runtime.voice_routes
    assert routes["type"] == "voice/routes"
    assert routes["thinking"]["where"] == "cloud"
    assert routes["thinking"]["provider"] == "Claude subscription"
    assert routes["hearing"]["where"] == "unknown"
    assert routes["voice"]["where"] == "unknown"
    assert routes["summary"] == "Thinking in the cloud · hearing and voice not reported"


def test_voice_routes_follow_the_built_speech_service(runtime, fakes, monkeypatch):
    """The voice part is read from the built LocalSpeechTTSService (its own
    address and voice), not from the setting."""
    monkeypatch.setattr("jarvis.bot.local_tts.LocalSpeechTTSService", RealLocalSpeechTTSService)
    runtime.settings.jarvis_tts_provider = "kokoro"
    runtime.settings.jarvis_local_tts_voice = "bm_daniel"
    runtime.settings.jarvis_local_tts_url = None
    build_pipeline(FakeTransport(), runtime)
    assert runtime.voice_routes["voice"] == {
        "where": "local", "on_this_mac": True, "provider": "Kokoro", "detail": "bm_daniel"}


def test_voice_routes_label_the_designed_voice(runtime, fakes, monkeypatch):
    monkeypatch.setattr("jarvis.bot.local_tts.LocalSpeechTTSService", RealLocalSpeechTTSService)
    runtime.settings.jarvis_tts_provider = "designed"
    runtime.settings.jarvis_local_tts_voice = "bm_daniel"
    runtime.settings.jarvis_local_tts_url = None
    build_pipeline(FakeTransport(), runtime)
    assert runtime.voice_routes["voice"] == {
        "where": "local", "on_this_mac": True,
        "provider": "Designed voice (Qwen3-TTS)", "detail": "designed:jarvis"}


async def test_agent_events_pushed_as_app_messages(runtime, fakes, monkeypatch,
                                                   capsys):
    """Plan Phase 6 step 6.3: delegate_start/delegate_done -> {"type":"agent",...}.

    The delegate_* pair owns the UI lifecycle (one status card per
    delegation); agent_start/agent_done are log-only so the UI never sees a
    duplicate working/done pair, and agent_tool feeds the card's progress.
    """
    captured = {}
    real = bp.build_delegate_tool

    def spy(sub_agents, on_event=None, max_parallel=3, **kwargs):
        captured["on_event"] = on_event
        return real(sub_agents, on_event=on_event, max_parallel=max_parallel,
                    **kwargs)

    monkeypatch.setattr(bp, "build_delegate_tool", spy)
    transport = FakeTransport()
    build_pipeline(transport, runtime)
    handler = captured["on_event"]
    assert handler is not None

    handler({"type": "delegate_start", "agent": "scheduler",
             "display_name": "Scheduler", "task": "t"})
    handler({"type": "agent_start", "agent": "scheduler",
             "display_name": "Scheduler", "task": "t"})
    handler({"type": "agent_tool", "agent": "scheduler",
             "display_name": "Scheduler", "tool": "get_time"})
    handler({"type": "agent_done", "agent": "scheduler",
             "display_name": "Scheduler"})
    handler({"type": "delegate_done", "agent": "scheduler",
             "display_name": "Scheduler", "ok": True, "detail": ""})
    await asyncio.sleep(0)  # flush scheduled create_task sends

    # Locked payload shape, sent inside the rtvi-ai server-message envelope
    # (D-005); the log-only agent_start/agent_done produce no UI message.
    payloads = [m["data"] for m in transport.sent]
    for m in transport.sent:
        assert m["label"] == "rtvi-ai"
        assert m["type"] == "server-message"
        assert m["id"]
    assert payloads == [
        {"type": "agent", "name": "scheduler", "display_name": "Scheduler",
         "state": "working", "run_id": None, "task": "t",
         # 2026-08-19 — the Agents tab card header shows the resolved
         # model. Absent from this synthetic event, so it arrives None.
         "model": None, "model_fallback": False,
         "model_unusable": False, "model_unusable_detail": ""},
        {"type": "agent_tool", "name": "scheduler",
         "display_name": "Scheduler", "tool": "get_time", "run_id": None},
        {"type": "agent", "name": "scheduler", "display_name": "Scheduler",
         "state": "done", "ok": True, "detail": "", "run_id": None},
    ]
    # Persistent stdout keeps the progress stages but excludes task/name data.
    output = capsys.readouterr().out
    assert "[AGENT] delegate_start" in output
    assert "[AGENT] agent_tool" in output
    assert output.count("[AGENT] agent_done") == 2
    assert "Scheduler" not in output
    assert "get_time" not in output


def test_dead_on_app_message_handler_removed():
    """MORTIMER_AGENT_TRUST_PLAN.md D19: the transport-level
    @transport.event_handler("on_app_message") handler never fired on the
    installed pipecat 1.4.0 runner stack (DEVIATIONS.md D-005) and has
    been deleted. Regression guard, mirroring the plan's own exact
    precondition command: exactly one "app-message" event registration
    remains (the working connection-level handler), and the dead
    "on_app_message" registration is gone."""
    import inspect

    source = inspect.getsource(bp)
    assert source.count('event_handler("app-message")') == 1
    assert 'event_handler("on_app_message")' not in source
    assert "def on_app_message(" not in source


def test_unwrap_client_message_shapes():
    """D-005: locked raw shape passes through; client-js envelope unwraps."""
    assert bp._unwrap_client_message({"type": "voice/set", "voice": "george"}) == {
        "type": "voice/set", "voice": "george"}
    env = {"id": "1", "label": "rtvi-ai", "type": "client-message",
           "data": {"t": "voice/set", "d": {"voice": "eric"}}}
    assert bp._unwrap_client_message(env) == {"type": "voice/set", "voice": "eric"}
    assert bp._unwrap_client_message({"type": "client-message",
                                      "data": "junk"}) is None
    assert bp._unwrap_client_message("not a dict") is None


def test_wrap_rtvi_envelope():
    wrapped = bp._wrap_rtvi({"type": "voice/current", "voice": "rachel"})
    assert wrapped["label"] == "rtvi-ai"
    assert wrapped["type"] == "server-message"
    assert wrapped["data"] == {"type": "voice/current", "voice": "rachel"}
    assert wrapped["id"]


async def test_transcript_logger_writes_both_roles(fresh_db, capsys):
    """User rows come from TranscriptObserver (D-007: the 1.4 user aggregator
    consumes TranscriptionFrame, so the processor never sees it); assistant
    rows still come from the TranscriptLogger processor.

    T4a K3 (gap-closure plan GC1): persistence is gated on the sensitive-turn
    holder, which is FAIL-CLOSED when unset (jarvis/bot/sensitive_turn.py).
    The live sites (cli.py, pipeline.py) set it before any turn; this test
    must too, exactly as test_orchestrator.py's
    test_user_and_assistant_rows_written already does for the orchestrator
    path. Reset via token so the ambient context doesn't leak into whatever
    test runs next in this process."""
    from pipecat.frames.frames import (
        LLMFullResponseEndFrame,
        LLMTextFrame,
        TranscriptionFrame,
        UserStoppedSpeakingFrame,
    )
    from pipecat.observers.base_observer import FramePushed
    from pipecat.processors.frame_processor import FrameDirection

    from jarvis.bot.sensitive_turn import SensitiveTurn, current_sensitive_turn
    from jarvis.bot.transcript_log import TranscriptObserver

    token = current_sensitive_turn.set(SensitiveTurn())
    try:
        observer = TranscriptObserver(session_id="s1")
        await observer.on_push_frame(FramePushed(
            source=None, destination=None,
            frame=TranscriptionFrame(
                text="PRIVATE_USER_TRANSCRIPT_CANARY_F25",
                finalized=True, user_id="u", timestamp="t"),
            direction=FrameDirection.DOWNSTREAM, timestamp=0))
        # D-007/review F13: the user side is buffered and only flushed (armed,
        # printed, persisted) at turn close, so a UserStoppedSpeakingFrame is
        # required after the transcription for the row to land.
        await observer.on_push_frame(FramePushed(
            source=None, destination=None,
            frame=UserStoppedSpeakingFrame(),
            direction=FrameDirection.DOWNSTREAM, timestamp=0))

        logger = TranscriptLogger(session_id="s1")

        async def noop(frame, direction):
            pass
        logger.push_frame = noop  # detach from pipeline plumbing

        assistant_text = "PRIVATE_ASSISTANT_TRANSCRIPT_CANARY_F25"
        await logger.process_frame(LLMTextFrame(text=assistant_text), None)
        await logger.process_frame(LLMFullResponseEndFrame(), None)

        output = capsys.readouterr().out
        assert "USER: [content omitted; chars=" in output
        assert "MORTIMER: [content omitted; chars=" in output
        assert "PRIVATE_USER_TRANSCRIPT_CANARY_F25" not in output
        assert assistant_text not in output

        from jarvis.db import get_conn
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT role, content FROM conversations WHERE session_id='s1' ORDER BY id"
            ).fetchall()
        assert [(r["role"], r["content"]) for r in rows] == [
            ("user", "PRIVATE_USER_TRANSCRIPT_CANARY_F25"),
            ("assistant", "PRIVATE_ASSISTANT_TRANSCRIPT_CANARY_F25"),
        ]
    finally:
        current_sensitive_turn.reset(token)


async def test_observer_logs_first_audio_latency(capsys):
    """Phase 5 first_audio TURN line comes from the D-007 observer: the locked
    order places TranscriptLogger upstream of the TTS service, so
    OutputAudioRawFrame never reaches the processor. The observer sees the
    frame once per downstream hop — the line must still be single-shot."""
    from pipecat.frames.frames import OutputAudioRawFrame, UserStoppedSpeakingFrame
    from pipecat.observers.base_observer import FramePushed
    from pipecat.processors.frame_processor import FrameDirection

    from jarvis.bot.transcript_log import TranscriptObserver

    observer = TranscriptObserver(session_id="s1")

    def pushed(frame):
        return FramePushed(
            source=None, destination=None, frame=frame,
            direction=FrameDirection.DOWNSTREAM, timestamp=0)

    await observer.on_push_frame(pushed(UserStoppedSpeakingFrame()))
    audio = OutputAudioRawFrame(audio=b"\x00\x00", sample_rate=24000, num_channels=1)
    await observer.on_push_frame(pushed(audio))  # TTS -> output transport hop
    await observer.on_push_frame(pushed(audio))  # output transport -> assistant agg hop

    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if "user_end->first_audio" in ln]
    assert len(lines) == 1
    assert lines[0].startswith("TURN user_end->first_audio = ")
    ms = int(lines[0].rsplit("=", 1)[1].strip().removesuffix("ms"))
    assert ms >= 0


# --- session lifecycle -----------------------------------------------------


class HandlerCapturingTransport(FakeTransport):
    """FakeTransport that stores registered event handlers so a test can fire them."""

    def __init__(self):
        super().__init__()
        self.handlers = {}

    def event_handler(self, name):
        def deco(fn):
            self.handlers[name] = fn
            return fn
        return deco


async def test_client_disconnect_ends_task_and_folds_memory(monkeypatch, tmp_path, caplog):
    """Regression: a client disconnect must end the PipelineTask.

    `run_session` blocks on `await runner.run(task)` and does its cleanup in the
    following `finally`: the session's memory fold-in and `watcher.stop()`. The
    on_client_disconnected handler previously only flipped a flag, so the task
    never ended, `runner.run` never returned, and that finally never ran —
    every session lost its memory (until process exit, and then only for the
    last session) and leaked one RemindersWatcher polling task per connection.

    This test models that shape: the fake runner blocks until the task is
    cancelled, so if the handler stops cancelling, the test times out.
    """
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))

    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    cancelled, folded, watcher_stopped, registry_stopped = [], [], [], []
    memory_watcher_stopped = []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()

        async def cancel(self):
            cancelled.append(True)
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.__dict__.setdefault("handlers", {})[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            # Real PipelineRunner.run returns when the task ends; blocking here
            # is what makes the missing cancel() observable as a hang.
            await task.wait_ended()

    class FakeWatcher:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            watcher_stopped.append(True)

    class FakeMemoryWatcher:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            memory_watcher_stopped.append(True)

    class FakeRegistry:
        def __init__(self, *a, **kw):
            pass

        async def start(self):
            pass

        async def stop(self):
            registry_stopped.append(True)

    class FakePusher:
        def bind(self, task):
            pass

    class FakeAggregators:
        def user(self):
            return SimpleNamespace()

        def assistant(self):
            return SimpleNamespace()

    async def fake_fold(settings_arg, session_id, **kwargs):
        # Phase 2 kill switch (MORTIMER_OPTIMIZATION_PLAN.md): pipeline.py
        # now passes extract_facts_and_observations=... as a kwarg.
        folded.append(session_id)
        return True

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    # T3.1: the per-session registry, so registry_stopped stays meaningful.
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    # WS-42: the session starts the routing CLI it will also stop.
    prestart = []

    class FakePrestart:
        def start(self):
            prestart.append("start")

        async def aclose(self):
            prestart.append("aclose")

    def fake_build_pipeline(transport, runtime):
        runtime.decision_prestart = FakePrestart()
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()

    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeWatcher)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeMemoryWatcher)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)

    transport = HandlerCapturingTransport()

    async def fire_disconnect():
        for _ in range(500):  # wait for run_session to register its handlers
            if "on_client_disconnected" in transport.handlers:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("on_client_disconnected was never registered")
        await transport.handlers["on_client_disconnected"](transport, None)

    # Without `await task.cancel()` in the handler this never returns.
    caplog.set_level(logging.INFO, logger=bp.__name__)
    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport), fire_disconnect()), timeout=10
    )

    assert cancelled == [True], "disconnect handler must cancel the PipelineTask"
    # Status spec P7: one session_disconnect line; WebSocket case, no code.
    lines = [r.getMessage() for r in caplog.records
             if r.getMessage().startswith("session_disconnect ")]
    assert len(lines) == 1, lines
    assert re.fullmatch(r"session_disconnect session=[0-9a-f-]{36} "
                        r"duration_s=\d+\.\d transport=ws close_code=unknown",
                        lines[0]), lines[0]
    assert folded, "memory fold-in did not run for the disconnected session"
    assert watcher_stopped, "RemindersWatcher was not stopped (leaks per connection)"
    assert memory_watcher_stopped, "MemorySweepWatcher was not stopped (leaks per connection)"
    assert registry_stopped, "skill registry was not stopped"
    assert prestart == ["start", "aclose"], "the waiting routing CLI outlived the session"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "env_value, expect_constructed",
    [("false", False), ("0", False), ("no", False), (" OFF ", False), (None, True)],
)
async def test_keyhealth_notice_kill_switch(monkeypatch, tmp_path, env_value, expect_constructed):
    """GC5 (gap-closure plan, 2026-09-04): JARVIS_KEYHEALTH_NOTICE_ENABLED
    gates construction of KeyHealthNotice exactly where
    JARVIS_PROGRESS_UPDATES_ENABLED is read. Same disconnect scaffold as
    test_client_disconnect_ends_task_and_folds_memory above."""
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    if env_value is None:
        monkeypatch.delenv("JARVIS_KEYHEALTH_NOTICE_ENABLED", raising=False)
    else:
        monkeypatch.setenv("JARVIS_KEYHEALTH_NOTICE_ENABLED", env_value)

    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    cancelled, folded, constructed = [], [], []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()

        async def cancel(self):
            cancelled.append(True)
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.__dict__.setdefault("handlers", {})[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeWatcher:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeMemoryWatcher:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeKeyHealthNotice:
        def __init__(self, *a, **kw):
            constructed.append(True)

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry:
        def __init__(self, *a, **kw):
            pass

        async def start(self):
            pass

        async def stop(self):
            pass

    class FakePusher:
        def bind(self, task):
            pass

    class FakeAggregators:
        def user(self):
            return SimpleNamespace()

        def assistant(self):
            return SimpleNamespace()

    async def fake_fold(settings_arg, session_id, **kwargs):
        folded.append(session_id)
        return True

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    # T3.1: the per-session registry, so registry_stopped stays meaningful.
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(
        bp, "build_pipeline",
        lambda transport, runtime: (
            FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()
        ),
    )
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeWatcher)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeMemoryWatcher)
    monkeypatch.setattr(bp, "KeyHealthNotice", FakeKeyHealthNotice)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)

    transport = HandlerCapturingTransport()

    async def fire_disconnect():
        for _ in range(500):
            if "on_client_disconnected" in transport.handlers:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("on_client_disconnected was never registered")
        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport), fire_disconnect()), timeout=10
    )

    assert cancelled == [True]
    assert folded
    if expect_constructed:
        assert constructed == [True], "KeyHealthNotice must be constructed when the switch is on"
    else:
        assert constructed == [], "KeyHealthNotice must not be constructed when the switch is off"


@pytest.mark.asyncio
async def test_timing_tools_are_bound_for_the_session_and_released_at_teardown(
        monkeypatch, tmp_path):
    """W12: build_pipeline registers progress_updates and follow_up before
    the things they drive exist; run_session binds the session's
    ProgressWatcher and FollowUps into runtime.timing, delivers follow-ups
    through inject_late_result, and clears and stops both at teardown.
    Same disconnect scaffold as test_keyhealth_notice_kill_switch."""
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    monkeypatch.delenv("JARVIS_PROGRESS_UPDATES_ENABLED", raising=False)
    monkeypatch.delenv("JARVIS_FOLLOW_UPS_ENABLED", raising=False)
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    seen: dict = {}

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            def register(fn):
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class Quiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeProgressWatcher(Quiet):
        stopped = False

        async def stop(self):
            FakeProgressWatcher.stopped = True

    class FakeFollowUps:
        stopped = False

        def __init__(self, deliver, is_speaking):
            seen["deliver"] = deliver
            seen["is_speaking"] = is_speaking

        async def stop(self):
            FakeFollowUps.stopped = True

    class FakeRegistry(Quiet):
        async def start(self):
            pass

    class FakePusher:
        def bind(self, task):
            pass

    class FakeAggregators:
        def user(self):
            return SimpleNamespace()

        def assistant(self):
            return SimpleNamespace()

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    def fake_build(transport, runtime):
        seen["runtime"] = runtime
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(bp, "build_pipeline", fake_build)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", Quiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", Quiet)
    monkeypatch.setattr(bp, "KeyHealthNotice", Quiet)
    monkeypatch.setattr(bp, "ProgressWatcher", FakeProgressWatcher)
    monkeypatch.setattr(bp, "FollowUps", FakeFollowUps)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)

    transport = HandlerCapturingTransport()

    async def fire_disconnect():
        for _ in range(500):
            if "on_client_disconnected" in transport.handlers:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("on_client_disconnected was never registered")
        timing = seen["runtime"].timing
        seen["during"] = {k: type(v).__name__ for k, v in timing.items()}
        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport), fire_disconnect()), timeout=10
    )

    assert seen["during"] == {"progress": "FakeProgressWatcher", "follow_ups": "FakeFollowUps"}
    assert seen["deliver"] is seen["runtime"].late_delivery["fn"]
    assert seen["deliver"].__name__ == "inject_late_result"
    assert seen["runtime"].timing == {}
    assert FakeProgressWatcher.stopped and FakeFollowUps.stopped


@pytest.mark.asyncio
async def test_stt_row_written_at_teardown(monkeypatch, tmp_path):
    """MORTIMER_SESSION_MISSES_PLAN.md S3 — Deepgram Flux emits no usage
    metric, so run_session's teardown bills the session's wall-clock as one
    `stt` ledger row (unit 'seconds'). Same disconnect scaffold as
    test_client_disconnect_ends_task_and_folds_memory; record_call is
    captured rather than written so the assertion is on the row's shape."""
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    recorded: list[dict] = []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.__dict__.setdefault("handlers", {})[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def start_async(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry(FakeQuiet):
        async def start(self):
            pass

    class FakeAggregators:
        def user(self):
            return SimpleNamespace()

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    # T3.1: the per-session registry, so registry_stopped stays meaningful.
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(
        bp, "build_pipeline",
        lambda transport, runtime: (
            FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()
        ),
    )
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: recorded.append(kw))

    transport = HandlerCapturingTransport()

    async def fire_disconnect():
        for _ in range(500):
            if "on_client_disconnected" in transport.handlers:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("on_client_disconnected was never registered")
        await asyncio.sleep(0.05)   # a measurable session, so quantity > 0
        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport), fire_disconnect()), timeout=10
    )

    stt = [r for r in recorded if r.get("rung") == "stt"]
    assert len(stt) == 1, recorded
    row = stt[0]
    assert row["provider"] == "deepgram"
    assert row["model"] == "flux-general-en"
    assert row["unit"] == "seconds"
    assert row["quantity"] > 0
    assert row["session_id"]
    # No token kwargs on a voice row.
    assert "input_tokens" not in row


@pytest.mark.asyncio
async def test_shared_registry_survives_session_teardown(monkeypatch, tmp_path):
    """Status spec T3.1 (L11): with JARVIS_REGISTRY_SHARED_ENABLED on (the
    default), two sessions in a row share ONE registry — started by the
    first, reused by the second, stopped by neither. Built through the
    factory, so bp.SkillRegistry is still what gets constructed."""
    from jarvis.skills import shared

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    monkeypatch.delenv("JARVIS_REGISTRY_SHARED_ENABLED", raising=False)
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    constructed, started, stopped, seen = [], [], [], []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.__dict__.setdefault("handlers", {})[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry:
        def __init__(self, *a, **kw):
            constructed.append(self)

        async def start(self):
            started.append(self)

        async def stop(self):
            stopped.append(self)

    class FakeAggregators:
        def user(self):
            return SimpleNamespace()

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    def fake_build_pipeline(transport, runtime):
        seen.append(runtime.registry)
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: None)

    async def one_session():
        transport = HandlerCapturingTransport()

        async def fire_disconnect():
            for _ in range(500):
                if "on_client_disconnected" in transport.handlers:
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("on_client_disconnected was never registered")
            await transport.handlers["on_client_disconnected"](transport, None)

        await asyncio.wait_for(
            asyncio.gather(bp.run_session(transport), fire_disconnect()), timeout=10
        )

    shared._reset_for_tests()
    try:
        await one_session()
        await one_session()
        assert len(constructed) == 1, "one registry per process"
        assert len(started) == 1, "started by the first session only"
        assert stopped == [], "session teardown never stops the shared registry"
        assert seen == [constructed[0], constructed[0]]
    finally:
        shared._reset_for_tests()


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [True, False])
async def test_late_result_hook_arms_the_neutralizer(monkeypatch, tmp_path, flag):
    """MORTIMER_SESSION_MISSES_PLAN.md S6 — run_session installs
    inject_late_result as the barge-in late-delivery hook: the note it
    appends to the user aggregator is the SAME dict the LateResultNeutralizer
    (in the task's observers) holds, so the observer's in-place rewrite is
    what the aggregator serves next. Same disconnect scaffold as above."""
    from jarvis.bot.late_result import LateResultNeutralizer

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=flag,   # the kill switch, both ways
        jarvis_memory_sweep_interval_s=300.0,
    )
    captured: dict = {}

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            captured["observers"] = list(observers or [])
            self._ended = asyncio.Event()

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.__dict__.setdefault("handlers", {})[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry(FakeQuiet):
        async def start(self):
            pass

    class FakeUserAggregator:
        def __init__(self):
            self.messages: list[dict] = []

        def add_messages(self, messages):
            self.messages.extend(messages)     # keeps the caller's objects, like pipecat

        async def push_context_frame(self, *a, **kw):
            pass

    user_agg = FakeUserAggregator()

    class FakeAggregators:
        def user(self):
            return user_agg

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    def fake_build_pipeline(transport, runtime):
        captured["runtime"] = runtime
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    # T3.1: the per-session registry, so registry_stopped stays meaningful.
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: None)

    transport = HandlerCapturingTransport()
    note = "[system] Background update: … Relay this to the user once …"

    async def drive():
        for _ in range(500):
            if "on_client_disconnected" in transport.handlers and "runtime" in captured:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("run_session never installed its handlers")
        fn = captured["runtime"].late_delivery["fn"]
        assert fn.__name__ == "inject_late_result"
        await fn(note)
        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(asyncio.gather(bp.run_session(transport), drive()), timeout=10)

    neutralizers = [o for o in captured["observers"] if isinstance(o, LateResultNeutralizer)]
    assert len(neutralizers) == 1, "exactly one LateResultNeutralizer in the task's observers"
    assert neutralizers[0].enabled is flag
    assert user_agg.messages[-1] == {"role": "user", "content": note}
    if flag:
        assert neutralizers[0].pending_count == 1
        # The held note is the very object the aggregator has (in-place rewrite works).
        assert neutralizers[0]._pending[0] is user_agg.messages[-1]
    else:
        # Disabled: the note still reaches the aggregator (pre-plan behaviour
        # exactly), and nothing is held to rewrite.
        assert neutralizers[0].pending_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("peer", ["127.0.0.1", "192.0.2.1", None])
async def test_notices_ride_the_greeting_and_a_dead_session_refuses_late_results(
        monkeypatch, tmp_path, peer):
    """Status spec T3.2 (L12), the pipeline half. A pending notice is spoken
    after the greeting, once (take_pending marks it delivered). While the
    session is alive inject_late_result appends and returns True; from the
    first statement of teardown it returns False WITHOUT touching the
    pipeline, which is what sends a late result to the outbox."""
    from jarvis import notices
    from jarvis.db import get_conn, run_migrations

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    monkeypatch.delenv("JARVIS_NOTICES_ENABLED", raising=False)
    run_migrations()
    notices.add_notice("late_result", "Developer", "The repo audit finished: 3 findings.")
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    captured: dict = {}
    alive_at_cancel: list[bool] = []
    notices._reset_live_session_for_tests()

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()
            self.handlers: dict = {}
            captured["task"] = self

        async def cancel(self):
            alive_at_cancel.append(captured["runtime"].alive)
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            # Real PipelineTask API (pipecat BaseObject.event_handler):
            # run_session registers on_pipeline_started for the greeting.
            def register(fn):
                self.handlers[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry(FakeQuiet):
        async def start(self):
            pass

    class FakeUserAggregator:
        def __init__(self):
            self.messages: list[dict] = []
            self.pushes = 0

        def add_messages(self, messages):
            self.messages.extend(messages)

        async def push_context_frame(self, *a, **kw):
            self.pushes += 1

    user_agg = FakeUserAggregator()

    class FakeAggregators:
        def user(self):
            return user_agg

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

        async def push(self, frame):
            captured.setdefault("local_speech", []).append(frame)

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    def fake_build_pipeline(transport, runtime, **kwargs):
        captured["runtime"] = runtime
        # build_pipeline records where the session runs; run_session sends it.
        runtime.voice_routes = {"type": "voice/routes", "summary": "stub"}
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), FakePusher()

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(
        bp, "load_voice_catalog",
        lambda: {"default": "rachel",
                 "voices": [{"id": "rachel", "label": "Rachel",
                             "local_voice": "af_rachel"}]},
    )
    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: None)

    transport = HandlerCapturingTransport()
    outcomes: list[bool] = []

    async def drive():
        for _ in range(500):
            if "on_client_connected" in transport.handlers and "runtime" in captured:
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("run_session never installed its handlers")
        # The greeting waits for the pipeline to start as well as the client
        # (jarvis/bot/connect_greeting.py, main); a real PipelineTask fires this.
        await captured["task"].handlers["on_pipeline_started"](captured["task"], None)
        await transport.handlers["on_client_connected"](transport, SimpleNamespace(client=SimpleNamespace(host=peer)))
        # Review finding 5(b): the connected session is the process's live
        # late-delivery target until it disconnects.
        live_hooks.append(notices.live_session_hook())
        outcomes.append(await captured["runtime"].late_delivery["fn"]("while alive"))
        await transport.handlers["on_client_disconnected"](transport, None)
        live_hooks.append(notices.live_session_hook())

    live_hooks: list = []
    await asyncio.wait_for(asyncio.gather(bp.run_session(transport, client_messages=SimpleNamespace(bind=lambda *a: None)), drive()), timeout=10)
    # Review finding 5(a): not alive from the top of on_client_disconnected,
    # before the pipeline is cancelled (not only from the teardown finally).
    assert alive_at_cancel == [False]
    assert live_hooks[0] is captured["runtime"].late_delivery["fn"]
    assert live_hooks[1] is None

    greeting = user_agg.messages[0]["content"]
    assert greeting == bp.CONNECT
    if peer == "127.0.0.1":
        frame, = captured["local_speech"]
        assert frame.text == "The repo audit finished: 3 findings."
        assert frame.append_to_context is False
    else:
        assert not captured.get("local_speech")
    assert "repo audit" not in str(user_agg.messages)
    assert outcomes == [True]
    # The local/cloud ring: sent once on connect, straight after the catalog.
    sent_types = [m["data"].get("type") for m in transport.sent]
    assert sent_types.count("voice/routes") == 1
    assert sent_types.index("voice/routes") == sent_types.index("voice/catalog") + 1
    assert user_agg.messages[-1] == {"role": "user", "content": "while alive"}

    runtime = captured["runtime"]
    assert runtime.alive is False
    before = (list(user_agg.messages), user_agg.pushes)
    assert await runtime.late_delivery["fn"]("after teardown") is False
    assert (user_agg.messages, user_agg.pushes) == before, "the dead pipeline was not touched"

    with get_conn() as conn:
        row = conn.execute("SELECT delivered_at FROM notices").fetchone()
    assert bool(row["delivered_at"]) == (peer == "127.0.0.1")


async def test_location_asks_this_sessions_client_first(runtime, fakes, monkeypatch):
    """Phase 2 D4 (D-L6): system_status topic "location" asks the client on
    this session's own channel; with a fix, IP is never called."""
    from jarvis import ambient_weather

    transport = FakeTransport()
    _, llm, _, _ = build_pipeline(transport, runtime)
    ip_calls = []
    monkeypatch.setattr(ambient_weather, "ip_location",
                        lambda *a, **k: ip_calls.append(True) or {})
    device = runtime.device_location
    assert device is not None and device.supported is False
    device.handle_message({"type": "location/hello", "version": 1, "authorization": "authorized"})

    sent = []

    async def send(message):
        sent.append(message)
        asyncio.get_running_loop().call_soon(device.handle_message, {
            "type": "location/result", "version": 1, "request_id": message["request_id"],
            "ok": True, "lat": 34.0754, "lon": -84.2941, "accuracy_m": 65, "age_s": 3,
            "label": "Alpharetta, GA"})
    device._send = send

    delivered = []

    class FakeParams:
        def __init__(self, arguments):
            self.arguments = arguments

        async def result_callback(self, result):
            delivered.append(result)

    await llm.functions["system_status"](FakeParams({"topic": "location"}))
    assert delivered == ["Location: Alpharetta, GA (from this device's own location, accurate to about 60 m)."]
    assert sent[0]["type"] == "location/request" and ip_calls == []


async def test_location_without_a_client_falls_back_to_ip(runtime, fakes, monkeypatch):
    from jarvis import ambient_weather

    _, llm, _, _ = build_pipeline(FakeTransport(), runtime)
    monkeypatch.setattr(ambient_weather, "ip_location",
                        lambda *a, **k: {"lat": 33.7, "lon": -84.4, "label": "Atlanta", "source": "ip"})
    delivered = []

    class FakeParams:
        def __init__(self, arguments):
            self.arguments = arguments

        async def result_callback(self, result):
            delivered.append(result)

    await llm.functions["system_status"](FakeParams({"topic": "location"}))
    assert delivered[0].startswith("Location: approximately Atlanta (from the internet connection, "
                                   "city-level; the app you're talking through hasn't shared a location)")


@pytest.mark.asyncio
async def test_voice_set_message_uses_the_sessions_one_switcher(monkeypatch, tmp_path):
    """Closure plan 10.4 row 10. The app's `voice/set` message goes through
    `runtime.voice_switcher`, the object build_pipeline also hands the
    set_voice tool. On connect the app is told the catalog id of the voice
    the session speaks with; a switch the speech service accepts pushes one
    settings frame and is echoed as `voice/current`; a refusal changes
    nothing, echoes the unchanged id, and speaks its fixed sentence only
    when the service is there to speak it."""
    from pipecat.frames.frames import TTSSpeakFrame, TTSUpdateSettingsFrame

    from jarvis import notices
    from jarvis.bot.voice_switch import (
        VOICE_NOT_OFFERED_MESSAGE,
        ServiceVoices,
        VoiceSwitcher,
    )
    from jarvis.db import run_migrations

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    run_migrations()
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    captured: dict = {}
    notices._reset_live_session_for_tests()
    catalog = {"default": "jarvis", "voices": [
        {"id": "jarvis", "label": "Jarvis", "local_voice": "designed:jarvis"},
        {"id": "daniel", "label": "Daniel", "local_voice": "bm_daniel"},
        {"id": "ghost", "label": "Ghost", "local_voice": "bm_ghost"},
    ]}
    service = {"answer": ServiceVoices(voices=("designed:jarvis", "bm_daniel"),
                                       designed={"designed:jarvis": "ready"})}
    pushed: list = []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()
            self.handlers: dict = {}
            captured["task"] = self

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            def register(fn):
                self.handlers[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry(FakeQuiet):
        async def start(self):
            pass

    class FakeUserAggregator:
        def add_messages(self, messages):
            pass

        async def push_context_frame(self, *a, **kw):
            pass

    user_agg = FakeUserAggregator()

    class FakeAggregators:
        def user(self):
            return user_agg

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

        async def push(self, frame):
            pushed.append(frame)

    class FakeConnection:
        """The SmallWebRTC connection: its app-message event is the receive path."""

        def __init__(self):
            self.handlers = {}

        def event_handler(self, name):
            def deco(fn):
                self.handlers[name] = fn
                return fn
            return deco

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    async def fetch(base_url, designed=True):
        return service["answer"]

    def fake_build_pipeline(transport, runtime):
        captured["runtime"] = runtime
        pusher = FakePusher()
        # What build_pipeline does: one switcher on the runtime, starting
        # from the provider's voice (here the kokoro default, bm_daniel).
        runtime.voice_switcher = VoiceSwitcher(
            catalog, push_frame=pusher.push, active_voice="bm_daniel", fetch=fetch)
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), pusher

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(bp, "load_voice_catalog", lambda: catalog)
    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: None)

    transport = HandlerCapturingTransport()
    connection = FakeConnection()

    def sent(kind):
        return [m["data"] for m in transport.sent if m["data"].get("type") == kind]

    async def drive():
        for _ in range(500):
            if ("on_client_connected" in transport.handlers and "runtime" in captured
                    and "app-message" in connection.handlers):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("run_session never installed its handlers")
        await captured["task"].handlers["on_pipeline_started"](captured["task"], None)
        await transport.handlers["on_client_connected"](transport, None)
        raw_app_message = connection.handlers["app-message"]
        switcher = captured["runtime"].voice_switcher

        async def app_message(conn, message):
            # The switch runs as its own task (review finding M1); each
            # voice/set is answered by exactly one voice/current.
            before = len(sent("voice/current"))
            await raw_app_message(conn, message)
            for _ in range(500):
                if len(sent("voice/current")) > before:
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("no voice/current after voice/set")

        # On connect: the catalog id whose local_voice is the active voice.
        assert sent("voice/catalog") == [
            {"type": "voice/catalog", "voices": catalog["voices"], "current": "daniel"}]

        # 1. A voice the service offers: one settings frame, echoed.
        await app_message(connection, {"type": "voice/set", "voice": "jarvis"})
        assert len(pushed) == 1 and isinstance(pushed[0], TTSUpdateSettingsFrame)
        assert pushed[0].delta.voice == "designed:jarvis"
        assert switcher.current == "jarvis"
        assert sent("voice/current")[-1] == {"type": "voice/current", "voice": "jarvis"}

        # 2. Unknown id: silent, unchanged, echoed (as before).
        await app_message(connection, {"type": "voice/set", "voice": "nobody"})
        assert len(pushed) == 1
        assert sent("voice/current")[-1]["voice"] == "jarvis"

        # 3. A catalog voice the service does not offer: nothing changes,
        # the fixed sentence is spoken, the unchanged id is echoed.
        await app_message(connection, {"type": "voice/set", "voice": "ghost"})
        assert len(pushed) == 2 and isinstance(pushed[1], TTSSpeakFrame)
        assert pushed[1].text == VOICE_NOT_OFFERED_MESSAGE
        assert switcher.current == "jarvis"
        assert sent("voice/current")[-1]["voice"] == "jarvis"

        # 4. The speech service not answering: nothing changes and nothing
        # is pushed (it could not be spoken); the unchanged id is echoed.
        service["answer"] = None
        await app_message(connection, {"type": "voice/set", "voice": "daniel"})
        assert len(pushed) == 2
        assert switcher.active_voice == "designed:jarvis"
        assert sent("voice/current")[-1]["voice"] == "jarvis"
        assert len(sent("voice/current")) == 4

        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport, webrtc_connection=connection), drive()),
        timeout=10)


@pytest.mark.asyncio
async def test_voice_set_does_not_hold_up_the_microphone(monkeypatch, tmp_path, caplog):
    """Review finding M1. On the WebSocket path the client-message processor
    sits directly after transport.input() and awaits each handler, so a
    handler that waits for the speech service holds every microphone frame
    behind it. The switch therefore runs as its own task: an audio frame sent
    right after `voice/set` passes at once, `voice/current` still follows
    when the switch finishes, and of two quick switches the later one wins
    even when the earlier one is slower. Uses the real ClientMessageProcessor.

    Review follow-up (2026-12-09): a switch that raises still answers with
    the unchanged id and is logged under its own label; a slow set_voice
    tool switch does not overtake a later voice/set; and the switch in
    flight at disconnect is observed to be cancelled."""
    import time

    from pipecat.frames.frames import InputAudioRawFrame, InputTransportMessageFrame
    from pipecat.processors.frame_processor import FrameDirection

    from jarvis.bot.ws_transport import ClientMessageProcessor

    from jarvis import notices
    from jarvis.bot.voice_switch import (
        ServiceVoices,
        VoiceSwitcher,
    )
    from jarvis.db import run_migrations

    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "session.db"))
    run_migrations()
    settings = SimpleNamespace(
        deepgram_api_key="dg", openai_api_key="sk", openai_base_url="http://llm",
        openai_model="m", jarvis_name="Jarvis",
        jarvis_user_name="Boss", jarvis_timezone="America/New_York",
        jarvis_units="imperial",
        jarvis_interruption_notice_enabled=True,
        jarvis_late_result_neutralize_enabled=True,
        jarvis_memory_sweep_interval_s=300.0,
    )
    captured: dict = {}
    notices._reset_live_session_for_tests()
    catalog = {"default": "jarvis", "voices": [
        {"id": "jarvis", "label": "Jarvis", "local_voice": "designed:jarvis"},
        {"id": "daniel", "label": "Daniel", "local_voice": "bm_daniel"},
        {"id": "ghost", "label": "Ghost", "local_voice": "bm_ghost"},
    ]}
    service = {"answer": ServiceVoices(voices=("designed:jarvis", "bm_daniel"),
                                       designed={"designed:jarvis": "ready"})}
    pushed: list = []

    class FakeTask:
        def __init__(self, pipeline, observers=None, params=None, rtvi_observer_params=None):
            self._ended = asyncio.Event()
            self.handlers: dict = {}
            captured["task"] = self

        async def cancel(self):
            self._ended.set()

        async def wait_ended(self):
            await self._ended.wait()

        def event_handler(self, name):
            def register(fn):
                self.handlers[name] = fn
                return fn
            return register

    class FakeRunner:
        async def run(self, task):
            await task.wait_ended()

    class FakeQuiet:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            pass

        async def stop(self):
            pass

    class FakeRegistry(FakeQuiet):
        async def start(self):
            pass

    class FakeUserAggregator:
        def add_messages(self, messages):
            pass

        async def push_context_frame(self, *a, **kw):
            pass

    user_agg = FakeUserAggregator()

    class FakeAggregators:
        def user(self):
            return user_agg

        def assistant(self):
            return SimpleNamespace()

    class FakePusher:
        def bind(self, task):
            pass

        async def push(self, frame):
            pushed.append(frame)

    class FakeConnection:
        """The SmallWebRTC connection: its app-message event is the receive path."""

        def __init__(self):
            self.handlers = {}

        def event_handler(self, name):
            def deco(fn):
                self.handlers[name] = fn
                return fn
            return deco

    async def fake_fold(settings_arg, session_id, **kwargs):
        return True

    async def fake_digest(settings_arg, session_id):
        return False

    # One entry per service lookup: seconds to wait, or an exception to raise.
    delays: list = []
    cancelled_lookups: list[float] = []
    finished_lookups: list[float] = []

    async def fetch(base_url, designed=True):
        step = delays.pop(0)
        if isinstance(step, Exception):
            raise step
        try:
            await asyncio.sleep(step)
        except asyncio.CancelledError:
            cancelled_lookups.append(step)
            raise
        finished_lookups.append(step)
        return service["answer"]

    def fake_build_pipeline(transport, runtime, client_messages=None):
        captured["runtime"] = runtime
        pusher = FakePusher()
        # What build_pipeline does: one switcher on the runtime, starting
        # from the provider's voice (here the kokoro default, bm_daniel).
        runtime.voice_switcher = VoiceSwitcher(
            catalog, push_frame=pusher.push, active_voice="bm_daniel", fetch=fetch)
        return FakePipeline([]), FakeLLM("k", "u", "m"), FakeAggregators(), pusher

    monkeypatch.setattr(bp, "load_settings", lambda: settings)
    monkeypatch.setattr(bp, "bridge_settings_to_env", lambda s: None)
    monkeypatch.setattr(bp, "run_migrations", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "setup_logging", lambda *a, **kw: None)
    monkeypatch.setattr(bp, "SkillRegistry", FakeRegistry)
    monkeypatch.setenv("JARVIS_REGISTRY_SHARED_ENABLED", "false")
    monkeypatch.setattr(bp, "load_voice_catalog", lambda: catalog)
    monkeypatch.setattr(bp, "build_pipeline", fake_build_pipeline)
    monkeypatch.setattr(bp, "PipelineTask", FakeTask)
    monkeypatch.setattr(bp, "PipelineRunner", FakeRunner)
    monkeypatch.setattr(bp, "RemindersWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "MemorySweepWatcher", FakeQuiet)
    monkeypatch.setattr(bp, "update_memory_from_session", fake_fold)
    monkeypatch.setattr(bp, "write_session_digest", fake_digest)
    monkeypatch.setattr(bp, "record_call", lambda **kw: None)

    transport = HandlerCapturingTransport()
    processor = ClientMessageProcessor()
    forwarded: list = []

    async def record(frame, direction=FrameDirection.DOWNSTREAM):
        forwarded.append(frame)

    processor.push_frame = record

    def sent(kind):
        return [m["data"] for m in transport.sent if m["data"].get("type") == kind]

    async def deliver(message):
        await processor.process_frame(
            InputTransportMessageFrame(message=message), FrameDirection.DOWNSTREAM)

    async def until(predicate, seconds=5.0):
        deadline = time.monotonic() + seconds
        while not predicate():
            assert time.monotonic() < deadline, "timed out"
            await asyncio.sleep(0.01)

    async def drive():
        for _ in range(500):
            if ("on_client_connected" in transport.handlers and "runtime" in captured
                    and processor.handlers):
                break
            await asyncio.sleep(0.01)
        else:
            raise AssertionError("run_session never bound its handlers")
        await captured["task"].handlers["on_pipeline_started"](captured["task"], None)
        await transport.handlers["on_client_connected"](transport, None)
        switcher = captured["runtime"].voice_switcher
        assert switcher.current == "daniel"

        # 1. A switch that takes 1.5 s; an audio frame right behind it.
        delays.append(1.5)
        audio = InputAudioRawFrame(audio=b"\x00\x00" * 160, sample_rate=16000, num_channels=1)
        started = time.monotonic()
        await deliver({"type": "voice/set", "voice": "jarvis"})
        await processor.process_frame(audio, FrameDirection.DOWNSTREAM)
        waited = time.monotonic() - started
        assert audio in forwarded
        assert waited < 0.5, f"the microphone frame waited {waited:.2f}s behind voice/set"
        assert sent("voice/current") == [] and switcher.current == "daniel"
        await until(lambda: len(sent("voice/current")) == 1)
        assert time.monotonic() - started >= 1.4
        assert sent("voice/current")[-1] == {"type": "voice/current", "voice": "jarvis"}
        assert switcher.current == "jarvis" and len(pushed) == 1

        # 2. Two quick switches, the first one slower: the later one wins.
        delays.extend([0.6, 0.05])
        await deliver({"type": "voice/set", "voice": "daniel"})
        await deliver({"type": "voice/set", "voice": "jarvis"})
        await until(lambda: len(sent("voice/current")) == 3)
        assert [m["voice"] for m in sent("voice/current")] == ["jarvis", "daniel", "jarvis"]
        assert [f.delta.voice for f in pushed] == ["designed:jarvis", "bm_daniel", "designed:jarvis"]
        assert switcher.current == "jarvis"

        # 3. A switch that raises: the app is still told the voice in use
        # (unchanged), and the failure is logged under the voice/set label.
        delays.append(RuntimeError("PRIVATE_CANARY_voice_set_5b9d"))
        with caplog.at_level("WARNING"):
            await deliver({"type": "voice/set", "voice": "daniel"})
            await until(lambda: len(sent("voice/current")) == 4)
            await until(lambda: "voice_set_handler_failed" in caplog.text)
        assert sent("voice/current")[-1] == {"type": "voice/current", "voice": "jarvis"}
        assert switcher.current == "jarvis" and len(pushed) == 3
        assert "typed_request_handler_failed" not in caplog.text
        assert "PRIVATE_CANARY" not in caplog.text

        # 4. The reviewer's probe: a slow set_voice tool switch started
        # first, a fast voice/set second. The later one is the one left in
        # effect, and the last voice/current names the voice actually set.
        _, set_voice_tool = bp.build_set_voice_tool(switcher)
        delays.extend([0.6, 0.05])
        tool_call = asyncio.create_task(set_voice_tool({"voice": "daniel"}))
        await asyncio.sleep(0.05)
        await deliver({"type": "voice/set", "voice": "jarvis"})
        await until(lambda: len(sent("voice/current")) == 5)
        assert (await tool_call).startswith("Voice switched to Daniel")
        assert [f.delta.voice for f in pushed[3:]] == ["bm_daniel", "designed:jarvis"]
        assert sent("voice/current")[-1]["voice"] == switcher.current == "jarvis"
        assert switcher.active_voice == pushed[-1].delta.voice

        # 4b. Review of PR #507: two voice/set messages and a set_voice call
        # overlapping. They apply in the order they arrived, so the tool call,
        # which arrived last, wins, and the last voice/current names it.
        announced = lambda: bp.send_voice_current(transport, switcher)  # noqa: E731
        _, announcing_tool = bp.build_set_voice_tool(switcher, announce=announced)
        delays.extend([0.3, 0.01, 0.01])
        await deliver({"type": "voice/set", "voice": "daniel"})
        await asyncio.sleep(0.05)
        await deliver({"type": "voice/set", "voice": "jarvis"})
        await asyncio.sleep(0.05)
        tool_call = asyncio.create_task(announcing_tool({"voice": "daniel"}))
        assert (await tool_call).startswith("Voice switched to Daniel")
        await until(lambda: len(sent("voice/current")) == 8)
        assert [f.delta.voice for f in pushed[5:]] == [
            "bm_daniel", "designed:jarvis", "bm_daniel"]
        assert sent("voice/current")[-1]["voice"] == switcher.current == "daniel"

        # 5. A switch still in flight at teardown is cancelled, not left running.
        delays.append(30.0)
        await deliver({"type": "voice/set", "voice": "daniel"})
        await asyncio.sleep(0.05)
        assert cancelled_lookups == [] and 30.0 not in finished_lookups
        await transport.handlers["on_client_disconnected"](transport, None)

    await asyncio.wait_for(
        asyncio.gather(bp.run_session(transport, client_messages=processor), drive()),
        timeout=20)
    await asyncio.sleep(0.05)
    # The 30 s lookup was cancelled by the session's teardown: it is over
    # now, well inside its 30 s, and it did not finish.
    assert cancelled_lookups == [30.0] and 30.0 not in finished_lookups
    assert captured["runtime"].voice_switcher.current == "daniel"
    assert len(sent("voice/current")) == 8
