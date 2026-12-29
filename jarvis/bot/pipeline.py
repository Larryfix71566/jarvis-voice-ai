"""Pipeline construction and session runner (plan Phase 4 step 4.2, Phase 5 step 5.1).

Locked processor order (Phase 5):
    transport.input()
      -> VADProcessor(SileroVADAnalyzer)          # D-004: VAD is a processor in pipecat 1.4
      -> DeepgramFluxSTTService (flux-general-en) # should_interrupt=False; interruptions come from the turn-start strategy
      -> context_aggregator.user()
      -> VoiceWorkflowInjector               # MORTIMER_VOICE_WORKFLOWS_PLAN.md D5
      -> SubscriptionVoiceLLMService         # Claude subscription only (2026-11-23)
      -> ReplyGuard                          # MORTIMER_VOICE_WORKFLOWS_PLAN.md D6
      -> TranscriptLogger
      -> LocalSpeechTTSService               # the local speech service, 127.0.0.1:7863 (WS-44)
      -> transport.output()
      -> context_aggregator.assistant()

Three functions are registered on the LLM: delegate_task, set_voice, and
remember (reliable-memory plan D6). run_session() owns everything
per-connection so bot.py's entry shape never changes again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Any
from zoneinfo import ZoneInfo

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (OutputTransportMessageUrgentFrame, LLMContextFrame,
    LLMFullResponseStartFrame, LLMFullResponseEndFrame, InterruptionFrame,
    TranscriptionFrame, UserStartedSpeakingFrame, BotStoppedSpeakingFrame,
    FunctionCallInProgressFrame, FunctionCallResultFrame, FunctionCallCancelFrame,
    TTSSpeakFrame)
from pipecat.observers.base_observer import BaseObserver
from pipecat.processors.frame_processor import FrameProcessor, FrameDirection
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext as LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMUserAggregatorParams,
)
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.services.deepgram.flux.base import DeepgramFluxSTTSettings
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.turns.user_start import MinWordsUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.utils.text.markdown_text_filter import MarkdownTextFilter

from jarvis.bot.ordinary_voice import (
    CONNECT, HOST_PUBLIC, PRIVATE_REPLY, OrdinaryAggregators, host_reply, loopback_speech_url,
    prepare_turn, public_utterance,
)
from jarvis import speaker
from jarvis.agents.base import load_sub_agents
from jarvis.agents.delegate import (
    DETACHED_DRAIN_TIMEOUT_S,
    build_delegate_tool,
    drain_detached,
    foreground_delegation_count,
    task_stop_command,
)
from jarvis.bot.connect_greeting import ConnectGreeting  # noqa: E402
from jarvis.bot.voice_guidance import (
    ReplyGuard,
    VoiceTurnState,
    VoiceWorkflowInjector,
    rtvi_observer_params,
    is_real_user_message,
)
from jarvis.agents.orchestration import (
    DecisionPrestart, build_hand_off_tool, fast_path_enabled, orchestrator_enabled,
    prestart_enabled,
)
from jarvis.bot.sensitive_turn import is_sensitive as _voice_is_sensitive
from jarvis.voice_workflows import wrap_delegate_handler
from jarvis.bot.follow_up import (
    FollowUps,
    build_follow_up_tool,
    build_progress_updates_tool,
    follow_ups_enabled,
    progress_updates_enabled,
)
from jarvis.bot.brief_tool import BriefJobs, brief_enabled, build_daily_brief_tool
from jarvis.bot.ws_transport import send_frame_checked
from jarvis.bot.status_tool import build_system_status_tool
from jarvis.bot.weather_tool import build_local_weather_tool
from jarvis.bot.weather_reuse import WeatherReuseBridge, current_weather_reuse, weather_reuse_scope
from jarvis.bot.weather_intent import (WeatherIntent, accepted_weather_intent, asked_for_location,
    current_weather_intent)
from jarvis.bot.device_location import DeviceLocation, resolve_location, summarize_location
from jarvis import ambient_weather
from jarvis.bitcoin import delivery as bitcoin
from jarvis.bot.console_actions import build_console_action_tool, _disclosed_inventory
from jarvis.bot.console_protocol import (
    ALLOWED_ACTIONS,
    MAX_MESSAGE,
    validate_inventory,
    validate_ready,
)
from jarvis.bot.console_protocol import hello as console_hello
from jarvis.bot.console_session import ConsoleSession
from jarvis.privacy_policy import DataPolicy, make_tool_execution_scope, validate_tool_result
from jarvis.voice_sources import VoiceSources, ClassifiedText, UNKNOWN, source_scope, text_policy, bound_context_type
from jarvis.runlog.context import get_run_id
from jarvis.bot.costs_tool import build_cost_summary_tool
from jarvis.bot.compose import AnswerComposer, composed_answers_enabled
from jarvis.bot.display import WeatherReportMerger, build_display_payload
from jarvis.bot.handoff_tools import (
    build_clear_clipboard_tool,
    build_read_clipboard_tool,
    build_show_commands_tool,
)
from jarvis.bot.interruption import InterruptionNotifier
from jarvis.bot.keyhealth_notice import KeyHealthNotice
from jarvis.bot.late_result import LateResultNeutralizer
from jarvis.bot.memory_watcher import (
    MemorySweepWatcher,
    process_automation_jobs,
    process_session_admission,
)
from jarvis.bot.model_route_tool import build_model_route_tool
from jarvis.bot.plan_watcher import PlanWatcher
from jarvis.bot.progress_watcher import ProgressWatcher, SpeakingStateTracker
from jarvis.bot.remember_tool import build_remember_tool
from jarvis.bot.reminders_watcher import RemindersWatcher
from jarvis.bot.research_watcher import ResearchWatcher
from jarvis.bot.screen_tool import build_list_screens_tool, build_view_screen_tool
from jarvis.bot.sensitive_turn import SensitiveTurn, arm_user_turn, current_sensitive_turn
from jarvis.bot.shared_content import (
    SharedContentService,
    analyze_shared_content_via_boundary,
    build_shared_content_tool,
    parse_voice_consent,
)
from jarvis.bot.shared_content_transfer import SharedContentTransferSession
from jarvis.bot.skill_runtime_reporter import run_skill_runtime_reporter
from jarvis.bot.speaker_gate import (
    GateState,
    SpeakerTap,
    SpeakerVerifiedMinWordsTurnStartStrategy,
    TranscriptGate,
)
from jarvis.bot.tool_schemas import supervisor_tool_schemas
from jarvis.bot.transcript_log import (
    TranscriptLogger,
    TranscriptObserver,
    _log_transcript,
    _persist,
)
from jarvis.bot.typed_request import (
    ApprovalBook,
    TypedRequestSession,
    APPROVAL_DECIDE,
    TURN_TYPED,
)
from jarvis.bot.ui_control import build_ui_control_tool
from jarvis.bot.ui_control import ui_control_enabled as ui_control_flag_enabled
from jarvis.bot.usage_watcher import UsageMetricsObserver
from jarvis.bot.delegation_ack import ACK_RESPONSE, LocalAcknowledgement, local_ack_enabled
from jarvis.prompts import LOCAL_ACK_GUIDANCE
from jarvis.bot.providers import build_tts, initial_tts_voice, local_tts_url, tts_usage_labels
from jarvis.bot.route_status import voice_routes_message
from jarvis.bot.voice_model import MODEL_REQUEST_GUIDANCE, VoiceModelSwitcher
from jarvis.sensitive import redact_account_details
from jarvis.bot.voice_switch import (
    VoiceSwitcher,
    build_set_voice_tool,
    catalog_summary,
    load_voice_catalog,
)
from jarvis.cli import bridge_settings_to_env
from jarvis.config import Settings, load_settings
from jarvis.status import status_enabled as jarvis_status_enabled
from jarvis.memory_automation import (
    heuristic_classifier as heuristic_classifier,
    memory_automation_enabled,
    process_classification_jobs as process_classification_jobs,
)
# NOT `from jarvis.council import prune` — that binds the MODULE
# jarvis/council/prune.py, and calling it raises "'module' object is not
# callable". The runlog line below looks identical and works only because
# jarvis/runlog/__init__.py re-exports the function; jarvis/council/__init__.py
# deliberately re-exports nothing (it is kept transport-free, D1). The two
# lines being visually identical while resolving differently is exactly why
# this survived review: council retention pruning failed silently on EVERY
# boot from 2026-08-22 to 2026-09-07 (16 `council_prune_failed` lines, one
# success before it), caught by reading the logs rather than by any test,
# because tests/unit/test_council_prune.py imports the function directly and
# so never exercised the path production actually uses.
from jarvis.council.prune import prune as prune_council
from jarvis.db import run_migrations
from jarvis.kb_digest import write_session_digest
from jarvis.logging_config import setup_logging
from jarvis.memory import (
    MEMORY_EXTRACTION_TIMEOUT_S,
    memory_extraction_v2_enabled,
    update_memory_from_session,
)
from jarvis.memory_automation_eval import ConfiguredMemoryClassifier
from jarvis.model_catalog import render_model_catalog
from jarvis.model_routing import ModelRouteError
from jarvis.prompts import (
    build_orchestrator_prompt,
    build_supervisor_prompt,
    render_agent_catalog,
)
from jarvis.runlog import RunLogger, reconcile_orphaned_runs, run_logger_scope
from jarvis.runlog import prune as prune_runlog
from jarvis.skills.registry import REPO_ROOT, SkillRegistry
from jarvis.toolresult import classify_tool_result
from jarvis.skills.shared import get_shared_registry, shared_enabled
from jarvis import notices

# Service imports are module-level names so tests can monkeypatch them.
# D-004: pipecat 1.4.0 class locations/settings classes differ from the
# plan's draft API (Flux under services.deepgram.flux.stt, ToolsSchema
# under adapters.schemas, FunctionSchema instead of raw OpenAI dicts,
# VAD as VADProcessor, interruptions via the turn-start strategy).
from jarvis.usage_ledger import record_call
from jarvis.vision import execution_route_summary, resolve_vision_execution_route

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForegroundRequest:
    request_id: str
    sequence: int
    input_timestamp: str
    input_user_id: str
    weather_intent: WeatherIntent | None = None
    task_stop: bool = False


_foreground_request: ContextVar[ForegroundRequest | None] = ContextVar(
    "foreground_request", default=None)
_FOREGROUND_FRAME_KEY = "mortimer_foreground_request"


class ForegroundRequests:
    """Session-local input provenance; no transcript persistence or time heuristic.

    Bind at the actual user-aggregator output, before a mutable context can
    acquire another turn. Each LLM frame and tool call retains that immutable
    binding, including sequential runners and detached delegation children.
    """
    def __init__(self, transport: Any, session_id: str, generation: str) -> None:
        self.transport, self.session_id, self.generation = transport, session_id, generation
        self.input_source: Any = None
        self.user_aggregator: Any = None
        self.parts: list[str] = []
        self.input_chars = 0
        self.input_overflow = False
        self.input_identity: tuple[str, str] | None = None
        self.local_ack: LocalAcknowledgement | None = None
        self.sequence = 0
        self.current: ForegroundRequest | None = None
        self.previous_weather_intent: WeatherIntent | None = None
        self.control_input: Callable[[str], str | None] | None = None
        self.control_note: dict | None = None
        self.boundaries: list[tuple[dict, ForegroundRequest]] = []
        self.calls: dict[str, ForegroundRequest | None] = {}
        self.seen_starts: list[int] = []
        self.aggregator_starts: list[int] = []
        self.assistant_aggregator: Any = None
        # Retain bounded immutable dispatch ownership after the handler has
        # returned; the SDK processes its result on another persistent task.
        self.continuation_calls: dict[str, ForegroundRequest | None] = {}
        self.assistant_running: dict[str, ForegroundRequest | None] = {}
        self.assistant_pending: dict[str, ForegroundRequest | None] = {}
        self.assistant_frame: ContextVar[Any] = ContextVar("foreground_assistant_frame", default=None)

    def install(self, input_source: Any, user_aggregator: Any, assistant_aggregator: Any = None) -> None:
        self.input_source, self.user_aggregator = input_source, user_aggregator
        # Unlike worker observers and function lifecycle events, this public
        # SDK hook is awaited synchronously before downstream frame delivery.
        input_source.add_event_handler("on_before_push_frame", self.before_push)
        user_aggregator.add_event_handler("on_before_push_frame", self.before_push)
        if assistant_aggregator is not None:
            self.assistant_aggregator = assistant_aggregator
            # These are public synchronous SDK hooks. Observe the actual
            # result-processing task before it creates a fresh UPSTREAM
            # context, including a deferred bot-stopped flush.
            assistant_aggregator.add_event_handler("on_before_process_frame", self.before_assistant_frame)
            assistant_aggregator.add_event_handler("on_after_process_frame", self.after_assistant_frame)
            assistant_aggregator.add_event_handler("on_before_push_frame", self.before_push)

    async def before_assistant_frame(self, _source, frame) -> None:
        self.assistant_frame.set(frame)
        if isinstance(frame, InterruptionFrame):
            # The SDK resets its deferred bot-stopped flush on interruption.
            # Retire only that abandoned batch; still-running/late calls keep
            # their immutable original dispatch ownership.
            self.assistant_pending.clear()
        elif isinstance(frame, FunctionCallInProgressFrame):
            self.assistant_running[frame.tool_call_id] = self.continuation_calls.get(frame.tool_call_id)
            while len(self.assistant_running) > 256:
                self.assistant_running.pop(next(iter(self.assistant_running)))
        elif isinstance(frame, FunctionCallCancelFrame):
            self.assistant_running.pop(frame.tool_call_id, None)
            self.assistant_pending.pop(frame.tool_call_id, None)
        elif isinstance(frame, FunctionCallResultFrame) and frame.tool_call_id in self.assistant_running:
            request = self.assistant_running[frame.tool_call_id]
            properties = frame.properties
            if properties is None or properties.is_final:
                self.assistant_running.pop(frame.tool_call_id, None)
            # Respect the public result callback's explicit no-continuation
            # contract. Queue/group and bot-speaking decisions stay SDK-owned.
            run_llm = properties.run_llm if properties and properties.run_llm is not None else frame.run_llm
            if frame.result and run_llm is not False:
                self.assistant_pending[frame.tool_call_id] = request
                while len(self.assistant_pending) > 256:
                    self.assistant_pending.pop(next(iter(self.assistant_pending)))

    async def after_assistant_frame(self, _source, _frame) -> None:
        self.assistant_frame.set(None)

    async def announce(self, request: ForegroundRequest, state: str) -> None:
        try:
            await asyncio.wait_for(send_app_message(self.transport, {
                "type": "console/turn", "version": 1, "session_id": self.session_id,
                "generation": self.generation, "request_id": request.request_id,
                "sequence": request.sequence, "state": state,
                "input_timestamp": request.input_timestamp, "input_user_id": request.input_user_id,
            }), timeout=0.25)
        except Exception:
            # A broken UI channel cannot stall voice or grant foreground.
            # Without the exact start envelope the native sink stays closed.
            _logger.info("foreground_request_delivery_unconfirmed")

    async def cancel(self, request: ForegroundRequest | None) -> None:
        if request is not None:
            if self.current == request:
                self.current = None
            await self.announce(request, "cancelled")

    async def accept_typed(self, text: str, timestamp: str, user_id: str) -> None:
        """Leave exactly the state a finalized transcript leaves (C7-py).

        A typed turn has no TranscriptionFrame, so without this ``before_push``
        would mint no request for it and its display payloads would carry a
        null origin. ``user_id`` is ``typed:<request_id>`` or
        ``approval:<approval_id>``, which is how the app matches the
        ``console/turn`` it receives to the message it sent.
        """
        await self.cancel(self.current)
        self.parts = [text.strip()]
        self.input_chars = len(self.parts[0])
        self.input_overflow = False
        self.input_identity = (timestamp, user_id)

    async def begin_host_answer(self, identity: tuple[str, str] | None) -> ForegroundRequest | None:
        """The request for a turn the host answers without a model.

        No context frame follows such a turn, so ``before_push`` never makes
        one, and the app would file the answer's card instead of opening it.
        ``identity`` is a typed turn's; a spoken turn's is already here.
        """
        identity = identity or self.input_identity
        if identity is None:
            return None
        self.sequence += 1
        request = ForegroundRequest(str(uuid.uuid4()), self.sequence, *identity)
        self.current = request
        await self.announce(request, "started")
        return request

    async def before_push(self, source, frame) -> None:
        if isinstance(frame, UserStartedSpeakingFrame):
            if source is self.user_aggregator:
                # The real aggregator broadcasts both directions. Its upstream
                # instance subsequently crosses the accepted source too; record
                # exact frame identity before SDK delivery so that echo cannot
                # erase an already accepted final transcript or cancel its turn.
                self.aggregator_starts = (self.aggregator_starts + [frame.id])[-64:]
                return
            if source is not self.input_source or frame.id in self.aggregator_starts:
                return
            # The same frame crosses several processors. A later hop must
            # not erase the accepted transcription accumulated in between.
            if frame.id not in self.seen_starts:
                self.seen_starts = (self.seen_starts + [frame.id])[-64:]
                self.parts = []
                self.input_chars = 0
                self.input_overflow = False
                self.input_identity = None
                await self.cancel(self.current)
            return
        if isinstance(frame, TranscriptionFrame) and source is self.input_source:
            text = frame.text.strip()
            timestamp, user_id = str(frame.timestamp or ""), str(frame.user_id or "")
            if (getattr(frame, "finalized", True) and text and timestamp
                    and len(timestamp) <= 128 and len(user_id) <= 128):
                if self.input_overflow or len(self.parts) >= 64 or self.input_chars + len(text) > 65536:
                    self.parts = []; self.input_identity = None; self.input_overflow = True
                    return
                self.parts.append(text)
                self.input_chars += len(text)
                self.input_identity = (timestamp, user_id)
            return
        if not isinstance(frame, LLMContextFrame):
            return
        if source is self.assistant_aggregator:
            cause = self.assistant_frame.get()
            actual_result = isinstance(cause, FunctionCallResultFrame) and cause.tool_call_id in self.assistant_pending
            deferred_result = isinstance(cause, BotStoppedSpeakingFrame)
            request = None
            if actual_result or deferred_result:
                owners = set(self.assistant_pending.values())
                # Bundled results from different/unknown requests have no
                # single owner. Never infer the newest user from shared context.
                if len(owners) == 1 and None not in owners:
                    request = next(iter(owners))
                self.assistant_pending.clear()
            frame.metadata[_FOREGROUND_FRAME_KEY] = request
            return
        if source is not self.user_aggregator:
            return
        messages = frame.context.get_messages()
        boundary = next((m for m in reversed(messages) if is_real_user_message(m)), None)
        request = next((r for m, r in self.boundaries if m is boundary), None)
        if request is None and boundary is not None and self.input_identity is not None:
            # Exact accepted-input equality is correlation, never semantic
            # classification or a model's claim to own a newer request.
            normalized = lambda value: " ".join(value.split())
            if normalized(boundary["content"]) == normalized(" ".join(self.parts)):
                if self.control_note is not None:
                    self.control_note["content"] = "[system] Prior task status superseded."
                    self.control_note = None
                if self.control_input is not None:
                    note = self.control_input(boundary["content"])
                    if note:
                        # Keep the actual user message last for existing voice
                        # workflow tracking. The note contains lifecycle facts,
                        # not task text or private output, and expires next turn.
                        self.control_note = {"role": "user", "content": "[system] " + note}
                        messages.insert(next(i for i, m in enumerate(messages) if m is boundary), self.control_note)
                self.sequence += 1
                intent = accepted_weather_intent(boundary["content"], self.previous_weather_intent,
                    location_asked=asked_for_location(messages, boundary))
                if intent.kind != "not_weather":
                    _logger.info("weather_intent kind=%s", intent.kind)
                request = ForegroundRequest(str(uuid.uuid4()), self.sequence, *self.input_identity,
                    weather_intent=intent, task_stop=task_stop_command(boundary["content"]) is not None)
                self.previous_weather_intent = intent
                self.boundaries = (self.boundaries + [(boundary, request)])[-64:]
                self.current = request
                # One accepted input grants one boundary. A copied context or
                # repeated injected text cannot mint a second foreground token.
                self.input_identity = None
                self.parts = []; self.input_chars = 0
                if self.local_ack is not None:
                    await self.local_ack.accept(request, boundary["content"])
                await self.announce(request, "started")
        # Even a later continuation of an old context keeps its old token.
        frame.metadata[_FOREGROUND_FRAME_KEY] = request

    def bind_calls(self, calls) -> None:
        request = _foreground_request.get()
        for call in calls:
            call_id = str(call.tool_call_id)
            binding = request
            if call_id in self.continuation_calls and self.continuation_calls[call_id] != request:
                binding = None  # Conflicting reused IDs cannot borrow a newer request.
            self.calls[call_id] = binding
            self.continuation_calls[call_id] = binding
        while len(self.calls) > 256:
            self.calls.pop(next(iter(self.calls)))
        while len(self.continuation_calls) > 256:
            self.continuation_calls.pop(next(iter(self.continuation_calls)))


def command_console_flag_enabled() -> bool:
    """The one read of ``JARVIS_COMMAND_CONSOLE_ENABLED`` (C7-py, contract 2.5).

    On unless the variable is explicitly ``false``, ``0`` or ``no``; a blank or
    unset value is on.
    """
    return os.environ.get("JARVIS_COMMAND_CONSOLE_ENABLED", "").strip().lower() not in (
        "false", "0", "no")


def approvals_flag_enabled() -> bool:
    """``JARVIS_APPROVALS_ENABLED`` (default on): the approval list and the
    spoken bare-yes check. Off leaves the voice path exactly as it was."""
    return os.environ.get("JARVIS_APPROVALS_ENABLED", "").strip().lower() not in (
        "false", "0", "no")


def typed_request_flag_enabled() -> bool:
    """``JARVIS_TYPED_REQUEST_ENABLED`` (default on, contract 2.4 rule 10)."""
    return os.environ.get("JARVIS_TYPED_REQUEST_ENABLED", "").strip().lower() not in (
        "false", "0", "no")


#: How long a typed turn waits for its own interruption to pass TranscriptLogger.
TYPED_INTERRUPT_WAIT_S = 1.0


class InterruptionPassed(BaseObserver):
    """Resolves a waiter once a given InterruptionFrame has left TranscriptLogger.

    TranscriptLogger clears the sensitive flag whenever an InterruptionFrame
    passes it. A typed turn interrupts and arms at the same moment, so arming
    before that frame arrives would let it clear the flag just set. The typed
    start therefore queues its own InterruptionFrame, waits here for that exact
    frame (by id) to pass, and only then clears and arms.
    """

    def __init__(self) -> None:
        super().__init__()
        self.source: Any = None
        self._waiting: dict[int, asyncio.Future] = {}

    def watch(self, frame_id: int) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        self._waiting[frame_id] = future
        return future

    def forget(self, frame_id: int) -> None:
        self._waiting.pop(frame_id, None)

    async def on_push_frame(self, data) -> None:
        frame = data.frame
        if (isinstance(frame, InterruptionFrame) and data.source is self.source
                and data.direction == FrameDirection.DOWNSTREAM):
            future = self._waiting.pop(frame.id, None)
            if future is not None and not future.done():
                future.set_result(True)


class BareYesGate(FrameProcessor):
    """Spoken half of the bare-yes rule (contract 3.10).

    Sits directly before the user aggregator. A finalized, non-empty transcript
    that is a bare yes while two or more approvals are open is dropped and a
    fixed question is spoken instead (no model call); everything else passes
    untouched. Any error passes the frame (fail open, as the speaker gate does).

    Known limit: a spoken turn that arrives as two final transcripts ("yes",
    then "the plan one") with two approvals open has its first transcript
    dropped and the question spoken, and the second goes to the Supervisor on
    its own. Nothing is approved wrongly in that case.
    """

    def __init__(self, book: ApprovalBook, *, is_sensitive, offer_pending, speak, **kwargs: Any):
        super().__init__(**kwargs)
        self._book, self._is_sensitive = book, is_sensitive
        self._offer_pending, self._speak = offer_pending, speak

    async def process_frame(self, frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if (direction == FrameDirection.DOWNSTREAM and isinstance(frame, TranscriptionFrame)
                and getattr(frame, "finalized", True) and (frame.text or "").strip()):
            question = None
            try:
                question = self._book.yes_verdict(
                    frame.text, sensitive=bool(self._is_sensitive()),
                    offer_pending=bool(self._offer_pending()), source="voice")
            except Exception:  # noqa: BLE001 - never eat a user's words on a fault
                _logger.warning("bare_yes_gate_error")
            if question is not None:
                try:
                    await self._speak(question)
                except Exception:  # noqa: BLE001
                    _logger.info("approval_question_not_spoken")
                return
        await self.push_frame(frame, direction)


async def start_typed_turn(runtime: Runtime, pusher: FramePusher, aggregators: Any,
                           text: str, tag: str) -> bool:
    """Make ``text`` the user's next turn, as a spoken one would be (C7-py).

    Queues its own InterruptionFrame (a spoken barge-in; in-flight delegations
    survive it) and waits, bounded, for that exact frame to pass
    TranscriptLogger BEFORE clearing and arming the sensitive flag: that logger
    clears the flag on every interruption, so arming first could be undone. If
    the frame never passes, nothing is stored and False is returned (the caller
    replies not_ready). No consent parsing, no speaker gate, no transcription
    frame and so no ``user-transcription`` echo.
    """
    if not runtime.alive:
        return False
    if getattr(runtime, "local_hearing", None) is not None:
        runtime.local_hearing.invalidate()
    interruption = InterruptionFrame()
    passed = runtime.interruption_passed.watch(interruption.id)
    await pusher.push(interruption)
    try:
        await asyncio.wait_for(passed, timeout=TYPED_INTERRUPT_WAIT_S)
    except asyncio.TimeoutError:
        runtime.interruption_passed.forget(interruption.id)
        _logger.warning("typed_turn_interruption_not_confirmed")
        return False
    if not runtime.alive:
        return False
    runtime.sensitive_turn.clear()
    # A tapped approval answers its own card, never a turn held for sending.
    policy, review = prepare_turn(text, runtime.sensitive_turn, answers=tag.startswith("typed:"))
    arm_user_turn(text)  # before anything is logged or stored
    if isinstance(aggregators, OrdinaryAggregators) and review.action != "send":
        await runtime.foreground_requests.cancel(runtime.foreground_requests.current)
        await pusher.push(TTSSpeakFrame(host_reply(review), append_to_context=False))
        return tag.startswith("typed:")  # An approval must remain pending.
    model_request = getattr(runtime, "model_request", None)
    if (tag.startswith("typed:") and model_request is not None
            and await model_request(text, (f"{time.time():.6f}", tag))):
        _log_transcript("USER:", text)
        await runtime.foreground_requests.cancel(runtime.foreground_requests.current)
        return True
    _log_transcript("USER:", text)
    if not _voice_is_sensitive():
        _persist(runtime.session_id, "user", text)
    sent = review.text if review.action == "send" else text
    await runtime.foreground_requests.accept_typed(sent, f"{time.time():.6f}", tag)
    runtime.voice_sources.append(aggregators.user(), sent, policy=policy)
    await aggregators.user().push_context_frame()
    return True


def request_bound_service(service_class, requests: ForegroundRequests):
    """Keep provider/model construction unchanged; scope its real frame call."""
    class RequestBoundService(service_class):
        async def push_frame(self, frame, direction=FrameDirection.DOWNSTREAM):
            if requests.local_ack is not None and isinstance(frame, LLMFullResponseStartFrame):
                request = _foreground_request.get()
                if request is not None and request.sequence == requests.local_ack.acknowledged_sequence:
                    frame.metadata[ACK_RESPONSE] = True
            return await super().push_frame(frame, direction)

        async def run_function_calls(self, calls):
            # Pipecat's event handlers run in detached tasks. Binding there
            # races its function runner; do this synchronously before the
            # real SDK dispatch (including a reused sequential runner).
            requests.bind_calls(calls)
            return await super().run_function_calls(calls)

        async def process_frame(self, frame, direction):
            if isinstance(frame, LLMContextFrame):
                request = frame.metadata.get(_FOREGROUND_FRAME_KEY)
                token = _foreground_request.set(request if isinstance(request, ForegroundRequest) else None)
                try:
                    return await super().process_frame(frame, direction)
                finally:
                    _foreground_request.reset(token)
            return await super().process_frame(frame, direction)
    return RequestBoundService


# Only successful weather tool execution marks a request. No task-text or
# forecast keyword inference, process-global callback, source cache or TTL.
_WEATHER_CONTEXT_NOTE = (
    "[Weather details omitted from retained Supervisor context. The original "
    "conversation transcript is unchanged. For weather again, use "
    "local_weather for here or delegate the named place to Analyst. The native "
    "workspace alone decides whether its original result is still fresh.]"
)


@dataclass
class _WeatherContextCall:
    owner: Any
    call_id: str
    used: bool = False

    def mark(self) -> None:
        self.used = True
        if self.call_id:
            self.owner.weather_calls.add(self.call_id)


_weather_context_call: ContextVar[_WeatherContextCall | None] = ContextVar(
    "weather_context_call", default=None)



async def _read_console_roadmap(runtime: Any, request: dict) -> dict:
    """Fixed-source, classified read; no delegation, model or provider call.

    The native client keeps ownership of the result and only applies this
    snapshot to the pending UUID after checking session and source identity.
    """
    arguments = {"path": "ROADMAP.md"}
    scope = make_tool_execution_scope(
        get_run_id() or request["request_id"], request["request_id"],
        request["request_id"], "repo_read_file", arguments,
        DataPolicy("confidential" if _voice_is_sensitive() else "approved_external",
                   "console-roadmap-refresh"))
    envelope = await asyncio.wait_for(runtime.registry.call_classified(
        "repo_read_file", arguments, execution_scope=scope), timeout=8.0)
    policy, content = validate_tool_result(scope, envelope)
    payload = build_display_payload("developer", "Developer", "repo_read_file", arguments, content)
    if payload is None or not isinstance(payload.get("roadmap"), dict):
        raise ValueError("roadmap_snapshot_unavailable")
    # An ordinary roadmap must never launder a newly protected source.
    # Keep the existing snapshot instead of transmitting protected content.
    if policy.level != "approved_external":
        raise ValueError("roadmap_source_protected")
    payload["data_policy"] = policy.level
    payload["roadmap_timezone"] = runtime.settings.jarvis_timezone
    if len(json.dumps(payload, ensure_ascii=True, allow_nan=False).encode("utf-8")) > 1200 * 1024:
        raise ValueError("roadmap_snapshot_too_large")
    return payload


def _mark_weather_context() -> None:
    call = _weather_context_call.get()
    if call is not None:
        call.mark()


class WeatherContextMinimizer(FrameProcessor):
    """Forget delivered forecast copies only at a later REAL user turn.

    Pipecat's universal context stores OpenAI-shaped tool messages (provider
    adapters translate a copy). Tool IDs and explicit late-note object identity
    are the authority, never model-generated task text. The original callback,
    transcript observer and TTS receive the complete answer. In a mixed turn,
    unrelated tool results remain intact; only the assistant's already-delivered
    prose is replaced alongside the weather result, so its paraphrase cannot
    reintroduce the stale forecast. No current-turn result is rewritten.
    """
    def __init__(self) -> None:
        super().__init__()
        self.weather_calls: set[str] = set()
        self.late_notes: list[dict] = []
        self.ready_calls: set[str] = set()
        self.ready_notes: set[int] = set()
        self.relay_turns: list[dict] = []
        self.context: Any = None
        self.active_relay: tuple[set[str], set[int], dict | None] | None = None

    def arm_late_note(self, message: dict) -> None:
        call = _weather_context_call.get()
        if call is not None and call.used:
            self.late_notes.append(message)
            # A cancelled function delivers through this note, not another
            # tool-result frame. Transfer ownership instead of retaining its
            # old call ID for the rest of the session.
            call.owner.weather_calls.discard(call.call_id)

    def begin_relay(self) -> None:
        messages = self.context.get_messages() if self.context is not None else []
        calls = {message.get("tool_call_id") for message in messages
                 if isinstance(message, dict) and message.get("role") == "tool"
                 and message.get("tool_call_id") in self.weather_calls}
        notes = {id(note) for note in self.late_notes if any(note is message for message in messages)}
        turn = next((message for message in reversed(messages) if is_real_user_message(message)), None)
        self.active_relay = (calls, notes, turn)

    def finish_relay(self) -> None:
        if self.active_relay is None:
            return  # a stale end frame must not consume a newly delivered note
        calls, notes, turn = self.active_relay
        self.ready_calls.update(calls)
        self.ready_notes.update(notes)
        if (calls or notes) and turn is not None and not any(turn is old for old in self.relay_turns):
            self.relay_turns.append(turn)
        self.active_relay = None

    def minimize(self, context: Any) -> None:
        self.context = context
        messages = context.get_messages()
        sources = getattr(self, "sources", None)
        source_snapshot = [(message, sources.message_policy(message)) for message in messages] if sources else []
        boundaries = [i for i, message in enumerate(messages) if is_real_user_message(message)]
        if not boundaries:
            return
        # A tool continuation or injected note is not a new user turn. Even
        # when another user has interrupted, a result appended after them is
        # still available for its first relay until a subsequent real turn.
        cutoff = boundaries[-1]
        affected = False
        consumed: set[str] = set()
        for message in messages[:cutoff]:
            if not isinstance(message, dict):
                continue
            if is_real_user_message(message):
                affected = any(message is turn for turn in self.relay_turns)
            # A delegate task can itself quote an older forecast. Retain its
            # tool identity and non-weather parallel calls, but not that copy.
            for tool_call in message.get("tool_calls", []) or []:
                if not isinstance(tool_call, dict) or tool_call.get("id") not in self.ready_calls:
                    continue
                function = tool_call.get("function")
                if isinstance(function, dict) and function.get("name") == "hand_off":
                    # WS-42: hand_off carries only a one-line note, never a task.
                    function["arguments"] = json.dumps({"note": _WEATHER_CONTEXT_NOTE})
                elif isinstance(function, dict) and function.get("name") == "delegate_task":
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except (ValueError, TypeError):
                        arguments = {}
                    agent = arguments.get("agent") if isinstance(arguments, dict) else None
                    function["arguments"] = json.dumps({"agent": agent or "analyst", "task": _WEATHER_CONTEXT_NOTE})
                affected = True
                if message.get("content"):
                    message["content"] = _WEATHER_CONTEXT_NOTE
            call_id = message.get("tool_call_id")
            weather_result = (message.get("role") == "tool"
                              and isinstance(call_id, str) and call_id in self.ready_calls)
            late_note = id(message) in self.ready_notes and any(message is note for note in self.late_notes)
            if weather_result or late_note:
                message["content"] = _WEATHER_CONTEXT_NOTE
                affected = True
                if weather_result:
                    consumed.add(call_id)
                if late_note:
                    self.ready_notes.discard(id(message))
                    self.late_notes = [note for note in self.late_notes if note is not message]
            elif affected and message.get("role") == "assistant" and message.get("content"):
                message["content"] = _WEATHER_CONTEXT_NOTE
        for message, policy in source_snapshot:
            sources.bind(message, policy)
        self.weather_calls.difference_update(consumed)
        self.ready_calls.difference_update(consumed)
        self.relay_turns = [turn for turn in self.relay_turns if any(turn is msg for msg in messages[cutoff:])]
        # Do not retain notes already removed by a context compactor.
        self.late_notes = [note for note in self.late_notes if any(note is msg for msg in messages)]

    async def process_frame(self, frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            self.minimize(frame.context)
        await self.push_frame(frame, direction)


class WeatherContextRelayObserver(BaseObserver):
    """Only the actual Supervisor's response boundaries can retire a result.

    Snapshot eligible call/note identities at START, so a result injected during
    an older response cannot be erased by that response's END. Frame forwarding
    through downstream processors must not create a second start/end cycle.
    """
    def __init__(self, owner: WeatherContextMinimizer, llm: Any) -> None:
        super().__init__()
        self.owner, self.llm = owner, llm

    async def on_push_frame(self, data) -> None:
        if data.direction != FrameDirection.DOWNSTREAM or data.source is not self.llm:
            return
        if isinstance(data.frame, LLMFullResponseStartFrame):
            self.owner.begin_relay()
        elif isinstance(data.frame, (LLMFullResponseEndFrame, InterruptionFrame)):
            self.owner.finish_relay()


def _weather_candidate_inventory(data: dict, subject_key: str) -> dict | None:
    """A host-only exact-key query projection; never a model-observed list."""
    if (type(data.get("revision")) is not int or data["revision"] < 0
            or not isinstance(data.get("results"), list) or len(data["results"]) > 100):
        return None
    matches = []
    for row in data["results"]:
        if not isinstance(row, dict) or row.get("subject_key") != subject_key:
            continue
        try:
            identity = str(uuid.UUID(row["id"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            return None
        matches.append({"id": identity, "subject_key": subject_key})
    projected = {"revision": data["revision"], "results": matches}
    if type(data.get("foreground_request_version")) is int and data["foreground_request_version"] == 1:
        projected["foreground_request_version"] = 1
    return projected


def _log_best_effort_failure(
    event: str, exc: Exception, *, session_id: str | None = None,
) -> None:
    """Record background/teardown failures without raw exception content."""
    session = f" session={session_id}" if session_id else ""
    _logger.warning("%s%s error_type=%s", event, session, type(exc).__name__)


def session_disconnect_line(session_id: str, duration_s: float,
                            transport: str, client: Any) -> str:
    """Status spec P7: the one ``session_disconnect`` log line."""
    code = getattr(client, "close_code", None)
    close_code = str(code) if isinstance(code, int) and not isinstance(code, bool) else "unknown"
    return (f"session_disconnect session={session_id} "
            f"duration_s={max(0.0, duration_s):.1f} transport={transport} "
            f"close_code={close_code}")


@dataclass
class Runtime:
    """Per-session resources shared by the pipeline and event handlers."""

    settings: Settings
    registry: SkillRegistry
    session_id: str
    # Capability generation shared by the pipeline's app-message handlers and
    # the inbound content transfer. Set by build_pipeline for this session.
    console_generation: str = ""
    weather_context: Any = field(default_factory=WeatherContextMinimizer)
    voice_sources: Any = field(default_factory=VoiceSources)
    # Awaited with a finished user turn; True when the host answered it as a
    # request to change or name the voice model (jarvis/bot/voice_model.py) or
    # for the Bitcoin chart (jarvis/bitcoin/delivery.py). A typed turn also
    # passes its input identity.
    model_request: Any = None
    foreground_requests: Any = None
    # Where hearing, thinking and voice run for this session (the app's
    # local/cloud ring). build_pipeline sets it from the services it built;
    # run_session sends it on connect.
    voice_routes: dict | None = None
    local_hearing: Any = None
    # False when no cloud recogniser was built, so no speech usage is billed.
    cloud_hearing: bool = True
    # The one voice-switch path (jarvis/bot/voice_switch.py): build_pipeline
    # creates it for the set_voice tool; run_session's voice/set handler and
    # the voice/catalog message use the same object.
    voice_switcher: Any = None
    # C3: per-connection AnswerComposer, None when the kill switch is off.
    display_composer: Any = None
    # C7-py: per-connection pending-approval list (None when
    # JARVIS_APPROVALS_ENABLED is off), the observer that tells the typed
    # start its interruption has passed TranscriptLogger, and that logger.
    approvals: Any = None
    interruption_passed: Any = None
    transcript_source: Any = None
    # Command Console state is created per pipeline in build_pipeline() and
    # read by run_session()'s message handlers. It lives here because the
    # two functions share no scope: #80 read these as build_pipeline locals
    # from run_session, a NameError on every connect (2026-09-23).
    command_console_enabled: bool = False
    # Console readiness, inventory revision and acknowledgement futures.
    # build_pipeline creates these; run_session's console handlers read the
    # SAME objects through the runtime (they are not in its scope otherwise).
    console_ready: dict = field(default_factory=lambda: {"value": False})
    console_inventory_revision: dict = field(default_factory=lambda: {"value": 0})
    console_waiters: dict = field(default_factory=dict)
    # One per-session model snapshot is disclosed to the native client and
    # reused by the approved shared-content request, so a preference edit
    # cannot silently change the destination after user approval.
    shared_content_route: Any = None
    shared_content_profile: dict[str, str] = field(
        default_factory=lambda: {"id": "vision-unavailable", "label": "Vision unavailable"}
    )
    # Barge-in survival (Larry 2026-08-21: "me continuing to talk should
    # not kill existing work"): late-bound delivery hook for delegation
    # results whose voice turn was cancelled mid-flight. build_pipeline
    # hands this holder to build_delegate_tool; run_session fills in
    # "fn" (the inject_context closure) once the aggregators exist. A
    # dict rather than a Callable field because the hook cannot exist yet
    # at construction time — same late-binding reason RemindersWatcher
    # takes inject= at run_session level.
    late_delivery: dict = field(default_factory=dict)
    # Status spec T3.2 (L12): False from the first statement of teardown.
    # inject_late_result checks it, so a result landing during or after
    # teardown goes to the notice outbox instead of a dead pipeline.
    alive: bool = True
    # Item 11 (2026-09-17): the detached delegation runs this session
    # started and has not seen finish. run_session drains it before
    # registry.stop(), because those runs call tools through this
    # session's registry and outlive the session by design.
    detached_runs: set = field(default_factory=set)
    # MORTIMER_VOICE_WORKFLOWS_PLAN.md Phase 2 D4 (D-L6): this session's
    # client location channel. build_pipeline creates it (it needs the
    # transport); run_session's app-message handlers feed it.
    device_location: Any = None
    # MORTIMER_VOICE_WORKFLOWS_PLAN.md D5/D10 — per-session voice-workflow
    # turn state (injector + reply guard) and the show_commands gate that
    # the delegate result hook stamps on every NEEDS-INPUT.
    voice_state: VoiceTurnState = field(default_factory=VoiceTurnState)
    handoff_gate: dict = field(default_factory=dict)
    # W12 (MORTIMER_VOICE_WORKFLOWS_PLAN.md Phase 4): the progress_updates
    # and follow_up tools are registered in build_pipeline, but what they
    # drive — the ProgressWatcher ("progress") and the session's FollowUps
    # ("follow_ups") — can only exist in run_session. Same late binding as
    # late_delivery above.
    timing: dict = field(default_factory=dict)
    # Tier 2 (2026-08-21): the live TranscriptGate instance when the
    # speaker gate is active, else None. run_session hands it to
    # TranscriptObserver so persisted USER lines match what the LLM
    # actually received — a dropped speaker's words must not reach the
    # conversations table (the memory sweep folds it into memory).
    speaker_gate: Any = None
    # T4a K3 — per-turn sensitive flag. Runtime OWNS the object's lifetime
    # (constructed per session, dies with it); the ContextVar in
    # jarvis/bot/sensitive_turn.py publishes a reference to THIS object and is
    # the single access path (review F15). Never persisted.
    sensitive_turn: SensitiveTurn = field(default_factory=SensitiveTurn)
    # GC5 (gap-closure plan, 2026-09-04) -- sub_agents is a local of
    # build_pipeline and not otherwise reachable from run_session, where
    # KeyHealthNotice is constructed; keyhealth_notice is stashed here so
    # the same finally block that stops the other watchers can stop it too.
    sub_agents: dict = field(default_factory=dict)
    # Private internal dispatcher for Skills authoring requests. It is never
    # registered as a Supervisor-visible model tool.
    skill_creator_dispatcher: Any = None
    skill_creator_dispatch_registered: bool = False
    keyhealth_notice: Any = None
    # One pending server-issued inbound-content offer. The offer is consumed
    # exactly once by a matching spoken consent phrase or native button.
    pending_content_offer: dict[str, Any] | None = None
    # Route selected and disclosed for a specific shared-content offer. Kept
    # only until that batch is analyzed/cancelled; never persisted.
    shared_content_routes: dict[str, Any] = field(default_factory=dict)


def adapt_to_pipecat(
    name: str, dict_handler, *, runlog_enabled: bool = False,
    session_id: str | None = None, weather_context: WeatherContextMinimizer | None = None,
    foreground_requests: ForegroundRequests | None = None,
    sources: VoiceSources | None = None,
):
    """Adapt a jarvis tool handler to pipecat's calling convention.

    D-009: pipecat 1.4 register_function handlers receive one
    FunctionCallParams object and deliver results via
    params.result_callback(...); jarvis function handlers keep the locked
    (arguments dict) -> confirmation str contract used by the Supervisor.

    2026-09-05 (MORTIMER_EVAL_CONFIG_PARITY_PLAN.md item E) — `name` is new,
    and the log line with it. Nothing anywhere recorded the Supervisor
    calling a DIRECT tool: agent_tool belongs to the sub-agents
    (jarvis/agents/base.py) and so never fires on a turn that delegated
    nothing, which is exactly the turn worth seeing. A turn that reached
    for ui_control instead of delegating was indistinguishable in the logs
    from a turn that simply answered.
    """

    async def wrapper(params):
        _logger.info("supervisor_tool tool=%s", name)
        tool_call_id = str(getattr(params, "tool_call_id", "") or "")
        request = foreground_requests.calls.get(tool_call_id) if foreground_requests is not None else None
        foreground_token = _foreground_request.set(request)
        intent_token = current_weather_intent.set(request.weather_intent if request else None)
        runlog = RunLogger(
            str(uuid.uuid4()), "supervisor", "Mortimer",
            "supervisor direct tool execution", session_id=session_id,
            enabled=runlog_enabled, sensitive=True,
        )
        runlog.start()
        runlog.tool_call(name, dict(params.arguments), tool_call_id=tool_call_id)
        started = time.perf_counter()
        result_known = False
        weather_token = (_weather_context_call.set(_WeatherContextCall(weather_context, tool_call_id))
                         if weather_context is not None else None)
        try:
            input_policy = (sources.policy_for_context(sources.context)
                            if sources is not None and sources.context is not None else UNKNOWN)
            with source_scope(input_policy) as result_sources:
                with run_logger_scope(runlog):
                    if name in {"delegate_task", "hand_off"} and request is not None and request.task_stop:
                        result = "REFUSED: this is an explicit task cancellation turn. No new delegated work was started."
                    else:
                        result = await dict_handler(params.arguments)
                if type(result) is ClassifiedText:
                    result_sources.observe(result.policy)
                elif not result_sources.observations:
                    result_sources.observe(UNKNOWN)
            if sources is not None:
                sources.tool_result(tool_call_id, result, result_sources.policy or UNKNOWN)
            if type(result) is ClassifiedText:
                result = str(result)
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
            result_text = (
                result if isinstance(result, str)
                else json.dumps(result, default=str)
            )
            outcome = classify_tool_result(name, result_text)
            # WS-38 2A: the closed reason survives this run's redaction.
            runlog.tool_result(
                name, result_text, int((time.perf_counter() - started) * 1000),
                outcome.ok, tool_call_id=tool_call_id, reason=outcome.reason,
            )
            result_known = True
            if name == "local_weather" and outcome.ok and weather_context is not None:
                _mark_weather_context()
            await params.result_callback(result)
            runlog.finish("supervisor tool completed")
        except asyncio.CancelledError:
            if foreground_requests is not None:
                await foreground_requests.cancel(request)
            if not result_known:
                runlog.tool_outcome_unknown(
                    name, tool_call_id, reason_code="cancelled_after_return",
                )
            runlog.finish("CANCELLED: supervisor tool execution was cancelled.")
            raise
        except Exception as exc:
            # The handler may have committed an effect before raising. Keep
            # only a bounded failure class and require reconciliation.
            if not result_known:
                runlog.tool_outcome_unknown(
                    name, tool_call_id, reason_code="unknown",
                )
            error_type = type(exc).__name__[:64] or "SupervisorToolError"
            runlog.finish(f"FAILED: supervisor tool raised ({error_type}).")
            raise
        finally:
            if foreground_requests is not None:
                foreground_requests.calls.pop(tool_call_id, None)
            _foreground_request.reset(foreground_token)
            current_weather_intent.reset(intent_token)
            if weather_token is not None:
                _weather_context_call.reset(weather_token)

    return wrapper


def _record_voice_tool_menu(llm: Any, context: Any) -> None:
    """Record the voice tool menu the capability receipt must match (WS-40)."""
    if not hasattr(llm, "record_tool_menu"):
        return  # A test double or a non-subscription service has no native menu.
    try:
        llm.record_tool_menu(context)
    except Exception as exc:  # noqa: BLE001 - diagnostic only; never blocks a session
        _logger.info("voice_tool_menu_unrecorded error=%s", type(exc).__name__)


def register_supervisor_tool(
    llm, name: str, dict_handler, *, runlog_enabled: bool = False,
    session_id: str | None = None, weather_context: WeatherContextMinimizer | None = None,
    foreground_requests: ForegroundRequests | None = None,
    sources: VoiceSources | None = None,
) -> None:
    """Register one direct Supervisor tool under a single spelling of its
    name — passing it twice invites a handler registered under the wrong
    one, which fails only at call time and only in production."""
    llm.register_function(
        name,
        adapt_to_pipecat(
            name, dict_handler, runlog_enabled=runlog_enabled,
            session_id=session_id, weather_context=weather_context,
            foreground_requests=foreground_requests, sources=sources,
        ),
    )


def bot_event_log(event: dict) -> None:
    """Emit a content-free stdout activity feed for the persistent bot log."""
    if event.get("type") == "delegate_start":
        print("[AGENT] delegate_start", flush=True)
    elif event.get("type") == "agent_tool":
        print("[AGENT] agent_tool", flush=True)
    elif event.get("type") in ("agent_done", "delegate_done"):
        print("[AGENT] agent_done", flush=True)


def _log_client_app_message_received(message_type: str) -> None:
    """Log only bounded events for client messages with dynamic text fields."""
    event = {
        "voice/set": "voice_set_received",
        "ui/noop": "ui_noop_received",
    }.get(message_type)
    if event is not None:
        print(f"[appmsg] {event}", flush=True)


def _log_console_validation_failure(kind: str, _error: ValueError) -> None:
    """Log a closed console rejection event without formatting input errors."""
    event = {
        "inventory": "console_inventory_rejected",
        "request": "console_request_rejected",
    }.get(kind, "console_validation_rejected")
    _logger.warning(event)


def _compose_display_items(composer: Any, payload: dict) -> list[tuple[dict, str | None]]:
    """``(payload, origin)`` pairs to send for ``payload``: just it when no
    composer exists (byte-identical to the legacy path), else the composer's
    output.  ``origin`` is ``None`` (the emit site's context stamps the
    request) except for the closing revision of an answer pushed out by the
    composer's cap, which carries its owning request id (contract 1.5 rule 10).
    """
    if composer is None:
        return [(payload, None)]
    request = _foreground_request.get()
    return composer.compose_items(payload, request_id=request.request_id if request else None)


def _compose_display(composer: Any, payload: dict) -> list[dict]:
    """Payloads only (no origins); the emit sites use ``_compose_display_items``."""
    return [item for item, _origin in _compose_display_items(composer, payload)]


async def _send_display(transport: Any, item: dict, origin: str | None) -> None:
    """Send one composed display payload; only the composer's emit helpers
    pass an explicit origin (every other caller keeps the context variable)."""
    message = {"type": "display", "display": item}
    if origin is None:
        await send_app_message(transport, message)
    else:
        await send_app_message(transport, message, origin_request_id=origin)


def make_agent_event_handler(transport: Any, composer: Any = None, approvals: Any = None) -> Any:
    """Plan Phase 6 step 6.3: log agent events AND feed them to the UI.

    on_event callbacks are sync (agents/base.py EventCallback), so the async
    app-message send is scheduled on the running loop. Message shapes:
    {"type": "agent", "name", "display_name", "state": "working",
     "task": <delegated task>} on delegate_start;
    {"type": "agent", "name", "display_name", "state": "done",
     "ok": <bool>, "detail": <failure reason or "">} on delegate_done;
    {"type": "agent_tool", "name", "display_name", "tool"} while a
    specialist calls a tool; and {"type": "display", "display": <payload>}
    when a tool result is display-worthy (see jarvis/bot/display.py).
    The delegate_* pair owns the lifecycle the UI shows (one status card
    per delegation); agent_start/agent_done remain log-only so the UI
    never sees duplicate working/done messages.
    """

    # W5 (MORTIMER_WEATHER_FAHRENHEIT_AND_RADAR_PLAN.md) — one instance per
    # connection, keyed internally by run_id, pairing get_weather +
    # get_weather_radar tool results into a single display card. See
    # jarvis.bot.display.WeatherReportMerger's own docstring for the
    # merge semantics (never suppresses a lone result).
    weather_merger = WeatherReportMerger()

    def _request_id() -> str | None:
        request = _foreground_request.get()
        return request.request_id if request else None

    def _compose(payload: dict) -> list[tuple[dict, str | None]]:
        # Inlined (not _compose_display) so this closure stays self-contained.
        if composer is None:
            return [(payload, None)]
        return composer.compose_items(payload, request_id=_request_id())

    def _schedule(message: dict, origin: str | None = None) -> None:
        try:
            if origin is None:
                coro = send_app_message(transport, message)
            else:
                coro = send_app_message(transport, message, origin_request_id=origin)
            asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()  # no running loop (tests calling the handler directly)

    def on_agent_event(event: dict) -> None:
        bot_event_log(event)
        etype = event.get("type")
        if etype == "agent_tool_result" and approvals is not None:
            # C7-py (contract 3.3): a preview result opens an approval entry.
            # The list never calls a tool; it only records what to ask about.
            try:
                approvals.observe(event, origin_id=_request_id(),
                                  sensitive=_voice_is_sensitive())
            except Exception:  # noqa: BLE001 - never break the event path
                _logger.warning("approval_observe_failed")
        if etype == "agent_tool_result":
            # Activity ticker (Larry 2026-08-21, "like how claude displays
            # updates to current work"): every finished tool call becomes
            # one line on the run's Agents card — truthful by construction,
            # since ok comes from the same classify_tool_result verdict the
            # run log records, not from a model narrating itself. Sent for
            # EVERY result, before the display-worthiness check below,
            # which only decides whether a separate content payload opens.
            tool_name = str(event.get("tool") or "")
            activity_msg: dict[str, Any] = {
                "type": "agent_activity",
                "name": event.get("agent"),
                "run_id": event.get("run_id"),
                "tool": tool_name,
                "ok": bool(event.get("ok", True)),
                "latency_ms": int(event.get("latency_ms") or 0),
            }
            # G7 (MORTIMER_SESSION_GAPS_AND_SELFEDIT_CONVERGENCE_PLAN.md):
            # the Agents-tab card shows SubAgent.model (the developer's OWN
            # resolved model, e.g. Haiku or kimi-k3) — but the model doing
            # the actual self-edit WORK is a separate planner picked inside
            # the admin sidecar and only known once selfedit_start/status
            # returns. Both mcp_selfedit tools echo it back as
            # `planner_model` (see mcp_servers/mcp_selfedit/logic.py) — ride
            # it on the SAME per-tool-call channel already sent for every
            # result, rather than inventing a second message type.
            if tool_name in ("selfedit_start", "selfedit_status"):
                try:
                    parsed = json.loads(str(event.get("result") or "{}"))
                except (TypeError, ValueError):
                    parsed = {}
                planner_model = parsed.get("planner_model") if isinstance(parsed, dict) else None
                if isinstance(planner_model, str) and planner_model:
                    activity_msg["planner_model"] = planner_model
            try:
                asyncio.get_running_loop().create_task(
                    send_app_message(transport, activity_msg))
            except RuntimeError:
                pass  # no running loop (tests calling the handler directly)
            if tool_name in ("get_weather", "get_weather_radar"):
                if bool(event.get("ok", True)):
                    _mark_weather_context()
                # W5 — route through the merger instead of displaying each
                # tool's result on its own; offer() returns a payload only
                # once both halves are accounted for (or None while still
                # waiting on the pair — see WeatherReportMerger).
                bridge = current_weather_reuse.get()
                arguments = event.get("arguments") if isinstance(event.get("arguments"), dict) else {}
                metadata = bridge.take_dispatch_metadata(tool=tool_name, arguments=arguments,
                    run_id=str(event.get("run_id") or "")) if bridge is not None else None
                payload = weather_merger.offer(
                    run_id=str(event.get("run_id") or ""),
                    agent=str(event.get("agent") or ""),
                    display_name=str(event.get("display_name") or ""),
                    tool=tool_name,
                    result_str=str(event.get("result") or ""),
                    arguments=arguments, metadata=metadata,
                )
            else:
                payload = build_display_payload(
                    agent=str(event.get("agent") or ""),
                    display_name=str(event.get("display_name") or ""),
                    tool=tool_name,
                    arguments=event.get("arguments")
                    if isinstance(event.get("arguments"), dict) else {},
                    result_str=str(event.get("result") or ""),
                    run_id=str(event.get("run_id") or "") or None,
                    **({"layout_hints": True} if composer is not None else {}),
                )
            if payload is None:
                return  # voice-only tool result, or still awaiting the pair
            # MORTIMER_AGENT_TRUST_PLAN.md D18: one INFO line whenever a
            # display payload is actually built, so MORTIMER_SIDE_DRAWER_
            # PLAN.md D36's surface routing (drawer vs. floating window)
            # is confirmable from logs alone, without a browser attached.
            _logger.info(
                "display_payload tool=%s surface=%s agent=%s kind=%s",
                event.get("tool"), payload.get("surface"),
                event.get("agent"), payload.get("kind"),
            )
            outgoing = _compose(payload)
            for extra, extra_origin in outgoing[:-1]:
                _schedule({"type": "display", "display": extra}, extra_origin)
            message = {"type": "display", "display": outgoing[-1][0]}
        elif etype == "delegate_start":
            if composer is not None:
                composer.delegation_started(_request_id(), str(event.get("run_id") or ""))
            message = {
                "type": "agent",
                "name": event.get("agent"),
                "display_name": event.get("display_name"),
                "state": "working",
                "run_id": event.get("run_id"),
                "task": str(event.get("task") or "")[:200],
                "model": event.get("model"),
                "model_fallback": bool(event.get("model_fallback", False)),
                "model_unusable": bool(event.get("model_unusable", False)),
                "model_unusable_detail": str(
                    event.get("model_unusable_detail") or "")[:200],
            }
        elif etype == "delegate_done":
            # W5 — a run that called only ONE of get_weather/
            # get_weather_radar leaves a lone half sitting in the merger
            # (offer() only fires once both are accounted for). Flush it
            # now rather than losing it silently: the run is over, so
            # nothing more is coming.
            if composer is not None:
                composer.delegation_finished(_request_id(), str(event.get("run_id") or ""))
            for flushed in weather_merger.finalize_all(str(event.get("run_id") or "")):
                for item, item_origin in _compose(flushed):
                    _schedule({"type": "display", "display": item}, item_origin)
            if composer is not None:
                completion = composer.take_completion(_request_id())
                if completion is not None:
                    _schedule({"type": "display", "display": completion})
            message = {
                "type": "agent",
                "name": event.get("agent"),
                "display_name": event.get("display_name"),
                "state": "done",
                "run_id": event.get("run_id"),
                "ok": bool(event.get("ok", True)),
                "detail": ("Task failed; protected details were not shared."
                           if not bool(event.get("ok", True)) else ""),
            }
        elif etype == "agent_tool":
            message = {
                "type": "agent_tool",
                "name": event.get("agent"),
                "run_id": event.get("run_id"),
                "display_name": event.get("display_name"),
                "tool": event.get("tool"),
            }
        else:
            return  # agent_start / agent_done: log-only (lifecycle is delegate_*)
        try:
            asyncio.get_running_loop().create_task(
                send_app_message(transport, message))
        except RuntimeError:
            pass  # no running loop (tests calling the handler directly)

    return on_agent_event


def make_private_result_sink(transport: Any) -> Any:
    """Deliver protected specialist output to the local result surface.

    This awaited path is separate from the fire-and-forget activity observer:
    delegate_task must not return a protected answer to the voice supervisor
    until the app-message send has completed successfully.
    """

    async def deliver(run_id: str, opaque_ref: str, body: str,
                      data_policy: str) -> bool:
        await send_app_message(transport, {
            "type": "display",
            "display": {
                "kind": "markdown",
                "title": "Protected local result",
                "body": body,
                "images": [],
                "basemap_images": [],
                "links": [],
                "agent": "Mortimer",
                "run_id": run_id,
                "ts": time.time(),
                "surface": "window",
                "tool": "protected_result",
                "data_policy": data_policy,
                "opaque_ref": opaque_ref,
            },
        })
        return True

    return deliver


class FramePusher:
    """Indirection so handlers built before the PipelineTask can push frames."""

    def __init__(self) -> None:
        self._task: Any = None

    def bind(self, task: Any) -> None:
        self._task = task

    async def push(self, frame: Any) -> None:
        if self._task is not None:
            await self._task.queue_frame(frame)


def _voice_switcher(catalog: dict, pusher: "FramePusher", settings: Any) -> VoiceSwitcher:
    """The session's voice switcher, starting from the voice the TTS provider
    builds with (jarvis/bot/providers.py)."""
    async def push(frame: Any) -> None:
        await pusher.push(frame)

    return VoiceSwitcher(
        catalog,
        push_frame=push,
        active_voice=initial_tts_voice(settings),
        base_url=local_tts_url(settings),
    )


# Deepgram Flux keyterm boosting — proper nouns this vocabulary-heavy
# console actually needs recognized. Static by design: deriving these
# from the model registry at boot would couple STT config to
# the model registry for marginal benefit. Observed failure this fixes:
# "Fable 5" -> "table five" -> "Clyde's frontier model" (2026-08-17).
STT_KEYTERMS = [
    "Mortimer", "Jarvis", "Fable", "Claude", "Opus", "Kimi",
    "geolocation", "self-edit",
]

def vad_stop_secs(settings: Any) -> float:
    """Turn-end silence window handed to the Silero VAD (WS-44 item F)."""
    return float(getattr(settings, "jarvis_vad_stop_secs", 2.5))


#: Peer addresses that count as this machine for daily_brief (R.10.5 condition 2).
BRIEF_LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1", "localhost"})


def resolve_voice_route():
    """The route for the saved voice model, else for the configured one.

    A saved choice can name a model the daily check found
    (jarvis/model_sync/available.py). If that model is no longer listed,
    after a rollback for example, voice still starts, on the configured
    model. Every other routing failure stays as loud as before.
    """
    from jarvis.model_routing import model_profile_exists, resolve_model_route, resolve_policy

    if not model_profile_exists(resolve_policy("voice_supervisor").profile):
        configured = resolve_policy("voice_supervisor", include_preferences=False)
        _logger.warning("voice_model_unlisted fallback=%s", configured.profile)
        return resolve_model_route("voice_supervisor", explicit_profile=configured.profile,
                                   explicit_route=configured.route)
    return resolve_model_route("voice_supervisor")


def build_pipeline(
    transport: Any, runtime: Runtime, pusher: FramePusher | None = None,
    client_messages: Any = None,
) -> tuple[Pipeline, Any, Any, FramePusher]:
    """Build the locked pipeline. Returns (pipeline, llm, aggregators, pusher).

    ``client_messages`` (a ``ClientMessageProcessor``) sits directly after
    ``transport.input()`` when given — the WebSocket transport's receive
    path for client app messages (native-audio plan §3.2 findings). The
    WebRTC case passes None and keeps its connection-level handler.
    """
    settings = runtime.settings
    # Larry 2026-11-23: models run only on the subscriptions. Refuse loudly,
    # before constructing any voice resource, when the subscription runtime
    # is switched off; there is no API to fall back to.
    from jarvis.provider_access import require_subscription_runtime
    require_subscription_runtime()
    if runtime.voice_sources.context is not None:
        runtime.voice_sources = runtime.voice_sources.for_new_context()
    pusher = pusher or FramePusher()
    console_generation = str(uuid.uuid4())
    runtime.console_generation = console_generation
    runtime.foreground_requests = ForegroundRequests(transport, runtime.session_id, console_generation)
    console_ready = runtime.console_ready
    console_inventory_revision = runtime.console_inventory_revision
    # One bounded acknowledgement future per request. The console tool waits
    # for the native client to apply the request, so voice cannot report
    # success merely because a frame was queued.
    console_waiters: dict[str, asyncio.Future[dict[str, Any]]] = runtime.console_waiters

    def await_console_result(request_id: str) -> asyncio.Future[dict[str, Any]]:
        # Called before send: creating this Future in an async body lost a
        # native acknowledgement delivered while the send callback yielded.
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        console_waiters[request_id] = future
        def finished(_future: asyncio.Future) -> None:
            if console_waiters.get(request_id) is future:
                console_waiters.pop(request_id, None)
            # One terminal, content-free breadcrumb per dispatched request.
            # Cancellation includes timeout/disconnect; do not invent its cause.
            action = getattr(_future, "_mortimer_console_action", None)
            if not isinstance(action, str) or action not in ALLOWED_ACTIONS:
                action = "unknown"
            status = "cancelled" if _future.cancelled() else "unconfirmed"
            if not _future.cancelled() and _future.exception() is None:
                reply = _future.result()
                value = reply.get("status") if isinstance(reply, dict) else None
                if isinstance(value, str) and value in {"ok", "noop", "needs_choice", "pending_user", "unsupported", "error"}:
                    status = value
            _logger.info("console_action action=%s status=%s", action, status)
        future.add_done_callback(finished)
        return future
    catalog = load_voice_catalog()

    sub_agents = load_sub_agents(settings, runtime.registry)
    runtime.sub_agents = sub_agents
    # C3: read once, default on; JARVIS_COMPOSED_ANSWERS_ENABLED=false sends
    # the legacy payload at every display site.
    display_composer = AnswerComposer() if composed_answers_enabled() else None
    runtime.display_composer = display_composer
    # C7-py: read once; off means no list, nothing published, no spoken check.
    if approvals_flag_enabled():
        def _emit_approval_message(message: dict) -> None:
            if not runtime.alive:
                return
            async def _send() -> None:
                try:
                    await send_app_message(transport, message)
                except Exception:  # noqa: BLE001
                    _logger.info("approval_message_delivery_unconfirmed")
            try:
                asyncio.get_running_loop().create_task(_send())
            except RuntimeError:
                pass  # no running loop (tests)

        def _schedule_approval_expiry(delay: float, fn: Any) -> Any:
            try:
                return asyncio.get_running_loop().call_later(delay, fn)
            except RuntimeError:
                return None

        runtime.approvals = ApprovalBook(
            session_id=runtime.session_id, generation=console_generation,
            emit=_emit_approval_message, schedule=_schedule_approval_expiry)
    runtime.interruption_passed = InterruptionPassed()
    delegate_schema, delegate_handler = build_delegate_tool(
        sub_agents,
        on_event=make_agent_event_handler(transport, display_composer, runtime.approvals),
        max_parallel=settings.jarvis_max_parallel_delegations,
        session_id=runtime.session_id,
        # Barge-in survival: run_session fills runtime.late_delivery["fn"]
        # with the inject_context closure once the aggregators exist, so a
        # delegation orphaned by user interruption can still deliver its
        # result into the conversation.
        late_delivery=runtime.late_delivery,
        in_flight=runtime.detached_runs,
        private_result_sink=make_private_result_sink(transport),
        # Phase 2 W5: Larry's current turn, for the named-source exemption.
        user_text=lambda: runtime.voice_state.user_text,
    )
    creator_dispatcher = delegate_handler.run_skill_creator
    runtime.foreground_requests.control_input = delegate_handler.control_input
    # MORTIMER_VOICE_WORKFLOWS_PLAN.md D16 — getattr with the production
    # defaults, because tests build this pipeline from SimpleNamespace
    # settings that predate these two fields.
    voice_workflows_on = bool(getattr(settings, "jarvis_voice_workflows_enabled", True))
    reply_guard_mode = getattr(settings, "jarvis_reply_guard_mode", "log")
    # D9 — wrap the regular delegation tool. The creator bridge stays attached
    # to the original dispatcher so the server uses the same Developer run.
    # WS-42: hand_off calls the unwrapped handler per step and is wrapped once
    # itself below, so the voice-workflow hook never runs twice on one result.
    raw_delegate_handler = delegate_handler
    orchestrator_on = orchestrator_enabled()
    # WS-42 fast path: with it on, delegate_task stays on the menu beside
    # hand_off, so a one-specialist turn skips the routing call.
    fast_path_on = fast_path_enabled()
    _logger.info("orchestrator_mode mode=%s",
                 "fast_path" if fast_path_on else ("hand_off" if orchestrator_on else "off"))
    delegate_handler = wrap_delegate_handler(
        delegate_handler,
        gate=runtime.handoff_gate,
        session_id=runtime.session_id,
        enabled=lambda: voice_workflows_on,
        is_sensitive=_voice_is_sensitive,
    )
    runtime.skill_creator_dispatcher = creator_dispatcher
    runtime.voice_switcher = _voice_switcher(catalog, pusher, settings)
    # After a switch made by voice the app is told, as after voice/set, so
    # its picker follows.
    _, set_voice_handler = build_set_voice_tool(
        runtime.voice_switcher,
        announce=lambda: send_voice_current(transport, runtime.voice_switcher))
    _, remember_handler = build_remember_tool(runtime.session_id)
    _, cost_summary_handler = build_cost_summary_tool()
    # Phase 2 D4 (D-L6): "where am I" asks THIS session's client first.
    runtime.device_location = DeviceLocation(
        lambda message: send_app_message(transport, message))

    async def _location_answer(protected: bool) -> str:
        result = await resolve_location(
            runtime.device_location, protected=protected,
            ip_lookup=lambda: asyncio.to_thread(ambient_weather.ip_location))
        return summarize_location(result)

    _, system_status_handler = build_system_status_tool(location=_location_answer)

    # WS-15 (MORTIMER_WEATHER_LOCATION_AND_RADAR_PLAN.md S3): current
    # weather from the same device-first resolver, never a place a model
    # wrote. Always registered (W8: no new kill switch).
    async def _weather_location(protected: bool) -> dict:
        return await resolve_location(
            runtime.device_location, protected=protected,
            ip_lookup=lambda: asyncio.to_thread(ambient_weather.ip_location))

    async def _push_weather_card(payload: dict) -> None:
        _mark_weather_context()
        _logger.info("display_payload tool=local_weather surface=%s agent=supervisor kind=%s",
                     payload.get("surface"), payload.get("kind"))
        for item, origin in _compose_display_items(display_composer, payload):
            await _send_display(transport, item, origin)

    local_weather_on = True
    # W12 — both read their kill switch once, here, and pass it to the menu,
    # the prompt and registration, so the three cannot disagree.
    progress_enabled = progress_updates_enabled()
    follow_up_enabled = follow_ups_enabled()
    _, progress_updates_handler = build_progress_updates_tool(runtime.timing)
    _, follow_up_handler = build_follow_up_tool(runtime.timing)

    # MORTIMER_VOICE_UI_PLAN.md U1/U6 — voice control of the console's UI
    # chrome. Kill switch read here, at the single registration site (same
    # env-first pattern as the council's): false = the tool is not
    # registered and not in the schema list, so the Supervisor cannot call
    # what it cannot see, and the prompt addendum is omitted to match.
    ui_control_enabled = ui_control_flag_enabled()
    # Status spec T2.5 — system_status is a direct tool behind
    # JARVIS_STATUS_TOOLS_ENABLED; read once here and passed explicitly to
    # the menu and the prompt so the three can never disagree (R9).
    status_enabled = jarvis_status_enabled()
    # WS-13 P3m (plan R.0f): daily_brief, the mail-headlines tool. Read once
    # here and passed to the menu, the prompt and registration.
    brief_on = brief_enabled()
    # The asking session's own transport facts, captured from pipecat's public
    # events: the peer address (the Starlette WebSocket's client host) and
    # whether the socket is still open. Both stay unset on WebRTC, and an
    # unknown peer is never eligible (R.10.5 conditions 1 and 2).
    brief_session: dict[str, Any] = {"peer": None, "open": False}
    brief_jobs = BriefJobs()
    runtime.brief_jobs = brief_jobs
    # The Bitcoin chart goes by the same facts, with or without the brief.
    if (brief_on or bitcoin.snapshot_dir() is not None) and client_messages is not None:
        @transport.event_handler("on_client_connected")
        async def _brief_on_connected(_transport: Any, websocket: Any) -> None:
            client = getattr(websocket, "client", None)
            host = getattr(client, "host", None)
            brief_session["peer"] = host if isinstance(host, str) else None
            brief_session["open"] = True

        @transport.event_handler("on_client_disconnected")
        async def _brief_on_disconnected(_transport: Any, _websocket: Any) -> None:
            brief_session["open"] = False
            brief_jobs.cancel_all()

    def _brief_eligible() -> bool:
        return (client_messages is not None and brief_session["open"]
                and brief_session["peer"] in BRIEF_LOOPBACK_PEERS)

    def _brief_connected() -> bool:
        return bool(brief_session["open"])

    async def _brief_send(payload: dict) -> None:
        await send_app_message_checked(transport, {"type": "display", "display": payload})

    _, daily_brief_handler = build_daily_brief_tool(
        registry=runtime.registry, send_display=_brief_send, jobs=brief_jobs,
        eligible=_brief_eligible, connected=_brief_connected,
        tz=ZoneInfo(settings.jarvis_timezone))
    # V3/V4: screen vision is a DIRECT Supervisor tool (like set_voice /
    # ui_control), never a delegation. Same kill-switch-at-registration
    # pattern as ui_control above.
    screen_enabled = os.environ.get(
        "JARVIS_SCREEN_ENABLED", ""
    ).strip().lower() not in ("false", "0", "no")
    _, view_screen_handler = build_view_screen_tool()
    _, list_screens_handler = build_list_screens_tool()

    async def _send_ui_message(message: dict) -> None:
        if message.get("type") == "console/request":
            pending = console_waiters.get(message.get("request_id"))
            if pending is not None:
                # Request metadata lives only as long as this existing waiter;
                # it never becomes another inventory or selection owner.
                pending._mortimer_console_action = message.get("action")
                args = message.get("args")
                pending._mortimer_inventory_scope = args.get("scope") if isinstance(args, dict) else None
        await send_app_message(transport, message)

    _, ui_control_handler = build_ui_control_tool(_send_ui_message)
    command_console_enabled = command_console_flag_enabled()
    runtime.command_console_enabled = command_console_enabled
    weather_query_lock = asyncio.Lock()

    async def _query_native_weather(*, subject_key: str, tool: str, days: int,
                                    units: str, run_id: str | None = None) -> dict:
        """Query the sole native cache under this connection's guarded waiter."""
        def refused(code: str) -> dict:
            return {"status": "refused", "code": code}

        origin = _foreground_request.get()
        if _voice_is_sensitive():
            return refused("protected_turn")
        if not console_ready["value"]:
            return refused("not_ready")
        async with weather_query_lock:
            if _voice_is_sensitive():
                return refused("protected_turn")
            async def request(action: str, args: dict, target: str | None = None,
                              observed_revision: int | None = None) -> dict:
                request_id = str(uuid.uuid4())
                pending = await_console_result(request_id)
                if action == "inventory":
                    # Filter only actual native metadata for this exact key;
                    # the model-facing inventory/disclosure remains untouched.
                    pending._mortimer_weather_subject_key = subject_key
                message = {"type": "console/request", "version": 1,
                    "session_id": runtime.session_id, "generation": console_generation,
                    "request_id": request_id, "revision": (console_inventory_revision["value"]
                        if observed_revision is None else observed_revision),
                    "action": action, "args": args}
                if target is not None:
                    message["target"] = target
                try:
                    await _send_ui_message(message)
                    return await asyncio.wait_for(pending, timeout=4.5)
                finally:
                    if not pending.done():
                        pending.cancel()

            try:
                inventory = await request("inventory", {"scope": "results"})
                if _voice_is_sensitive():
                    return refused("protected_turn")
                data = inventory.get("data")
                if inventory.get("status") not in {"ok", "applied"} or not isinstance(data, dict):
                    return refused("invalid_reply")
                revision = data.get("revision")
                rows = data.get("results")
                if type(revision) is not int or revision < 0 or not isinstance(rows, list):
                    return refused("invalid_reply")
                console_inventory_revision["value"] = max(console_inventory_revision["value"], revision)
                if not rows:
                    return {"status": "miss", "code": "no_matching_result"}
                if len(rows) != 1:
                    return refused("ambiguous_result")
                target = rows[0].get("id")
                if (not isinstance(target, str) or rows[0].get("subject_key") != subject_key):
                    return refused("invalid_reply")
                args = {"subject_key": subject_key, "tool": tool, "days": days,
                        "units": units, "ordinary_turn": True}
                if origin is not None and data.get("foreground_request_version") == 1:
                    args["origin_request_id"] = origin.request_id
                if run_id is not None:
                    args["run_id"] = run_id
                reply = await request("weather_reuse", args, target, observed_revision=revision)
                if _voice_is_sensitive():
                    return refused("protected_turn")
                code = reply.get("code")
                source = reply.get("data")
                if reply.get("status") == "ok" and code == "cache_hit" and isinstance(source, dict):
                    final_revision = source.get("revision")
                    if type(final_revision) is not int or final_revision < revision:
                        return refused("invalid_reply")
                    console_inventory_revision["value"] = max(console_inventory_revision["value"], final_revision)
                    return {"status": "hit", "code": code,
                        **{key: source.get(key) for key in ("weather_source", "ts", "fresh_until")}}
                if reply.get("status") == "ok" and code in {"cache_missing", "cache_expired", "cache_incomplete"}:
                    return {"status": "miss", "code": code}
                reasons = {"stale_selection", "result_unavailable", "protected_result", "protected_turn",
                           "not_ready", "unsupported", "ambiguous_result"}
                return refused(code if isinstance(code, str) and code in reasons else "invalid_reply")
            except asyncio.TimeoutError:
                return refused("timeout")
            except asyncio.CancelledError:
                raise
            except Exception:
                return refused("query_failed")

    _, local_weather_handler = build_local_weather_tool(
        locate=_weather_location, push_display=_push_weather_card,
        reuse=WeatherReuseBridge(_query_native_weather) if command_console_enabled else None)

    async def weather_delegate_handler(arguments: dict) -> Any:
        # Detached runs inherit this request-owned ContextVar. Its bridge
        # carries consumed dispatch timing only, with no reusable source cache.
        with weather_reuse_scope(WeatherReuseBridge(_query_native_weather)):
            return await delegate_handler(arguments)
    shared_content_enabled = command_console_enabled and os.environ.get(
        "JARVIS_SHARED_CONTENT_ENABLED", "false").strip().lower() in ("1", "true", "yes")
    vision_route = None
    routing_enabled = (
        getattr(settings, "jarvis_model_routing_enabled", False)
        or os.environ.get("JARVIS_MODEL_ROUTING_ENABLED") == "1"
    )
    vision_profile = {"id": "vision-unavailable", "label": "Vision unavailable"}
    if shared_content_enabled:
        try:
            vision_route = resolve_vision_execution_route(routing_enabled=routing_enabled)
            vision_profile = execution_route_summary(vision_route)
        except Exception as exc:  # noqa: BLE001 — disclose unavailable, never select a fallback
            _logger.warning("shared_content_route_unavailable error_type=%s", type(exc).__name__)
    runtime.shared_content_route = vision_route
    runtime.shared_content_profile = vision_profile

    def _resolve_shared_content_offer(batch_id: str) -> dict[str, str]:
        """Resolve and remember the route at the moment this batch is offered."""
        runtime.shared_content_routes.clear()
        try:
            selected = resolve_vision_execution_route(routing_enabled=routing_enabled)
        except Exception as exc:  # noqa: BLE001 — no fallback after route failure
            runtime.shared_content_routes[batch_id] = None
            _logger.warning("shared_content_route_unavailable error_type=%s", type(exc).__name__)
            return {"id": "vision-unavailable", "label": "Vision unavailable"}
        runtime.shared_content_routes[batch_id] = selected
        return execution_route_summary(selected)
    _, console_action_handler = build_console_action_tool(
        _send_ui_message, session_id=runtime.session_id,
        generation=console_generation,
        revision=lambda: console_inventory_revision["value"],
        await_result=await_console_result,
        is_ready=lambda: console_ready["value"],
    )
    _, model_route_handler = build_model_route_tool()
    _, shared_content_handler = build_shared_content_tool(
        _send_ui_message, session_id=runtime.session_id,
        generation=console_generation,
        profile=_resolve_shared_content_offer,
        on_offer=lambda message: setattr(runtime, "pending_content_offer", {
            "message": message, "expires_at": time.monotonic() + 120.0,
        }),
    )

    # MORTIMER_HANDOFF_LOOP_PLAN.md H3/H4/H6 — the handoff loop: show a
    # command in the display window, let Larry run it, read the output back
    # from the clipboard, continue. Same kill-switch-at-registration
    # pattern as ui_control/screen above.
    clipboard_enabled = os.environ.get(
        "JARVIS_CLIPBOARD_ENABLED", ""
    ).strip().lower() not in ("false", "0", "no")

    def _emit_display(payload: dict) -> None:
        """Direct-tool display payloads. Sub-agent tool results go through
        build_display_payload in on_agent_event; a direct Supervisor tool
        has no agent run, so it publishes its own payload in the same
        message shape the client already handles."""
        _logger.info("display_payload tool=%s surface=%s agent=%s kind=direct",
                     payload.get("tool"), payload.get("surface"), "supervisor")
        for item, origin in _compose_display_items(display_composer, payload):
            asyncio.create_task(_send_display(transport, item, origin))

    # Late-bound: the context aggregators are created further down, after
    # tools are registered. The holder is populated there; a tool can only
    # ever be CALLED once the pipeline is running, so it is always set by
    # the time this is read.
    _context_holder: dict[str, Any] = {}

    async def _inject_silent_clipboard(text: str) -> None:
        """H5 — append to the LIVE context without becoming a transcript
        entry. MemoryWatcher folds the transcript into long-term memory via
        an LLM extraction call, so clipboard content in the transcript
        could be persisted as a durable fact — a password copied moments
        earlier included. The exclusion is structural: this is not the
        speech path, and TranscriptObserver only sees the speech path."""
        user_agg = _context_holder.get("user")
        if user_agg is None:  # pragma: no cover - pipeline always sets it
            _logger.warning("clipboard_inject_dropped reason=no_context")
            return
        message = {"role": "user", "content": str(text)}
        runtime.voice_sources.bind(message, text_policy(text))
        user_agg.add_messages([message])

    def _clipboard_call(path: str, post: bool = False) -> dict:
        """One owner of the armed flag: the sidecar. The bot could run
        pbpaste itself (both processes are on Larry's Mac), but then the
        armed state would exist in two places and a clear in one would not
        arm the other."""
        from mcp_servers.mcp_selfedit.logic import AdminClient

        try:
            client = AdminClient()
            return client.post(path) if post else client.get(path)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("clipboard_sidecar_unreachable error_type=%s",
                            type(exc).__name__[:64])
            return {"ok": False,
                    "error": "The admin sidecar isn't running, so I can't reach "
                             "the clipboard. It comes back when Mortimer's services "
                             "are restarted."}

    _, show_commands_handler = build_show_commands_tool(
        _emit_display,
        lambda: _clipboard_call("/api/clipboard/clear", post=True),
        gate=runtime.handoff_gate,   # MORTIMER_VOICE_WORKFLOWS_PLAN.md D10
    )
    _, clear_clipboard_handler = build_clear_clipboard_tool(
        lambda: _clipboard_call("/api/clipboard/clear", post=True),
    )
    _, read_clipboard_handler = build_read_clipboard_tool(
        lambda: _clipboard_call("/api/clipboard"),
        _inject_silent_clipboard,
        _emit_display,
    )

    agent_catalog = render_agent_catalog([
        {"name": a.name, "display_name": a.display_name,
         "description": a.description}
        for a in sub_agents.values()
    ])
    hand_off_schema = None
    hand_off_handler = None
    if orchestrator_on:
        # WS-42 (Option B): the router sees the specialist and model catalogs
        # the voice prompt used to carry for task writing.
        orchestrator_prompt = build_orchestrator_prompt(
            jarvis_name=settings.jarvis_name,
            timezone=settings.jarvis_timezone,
            agent_catalog=agent_catalog,
            model_catalog=render_model_catalog(),
        )
        # One routing CLI waits per session; the session's teardown stops it.
        runtime.decision_prestart = DecisionPrestart() if prestart_enabled() else None
        hand_off_schema, _raw_hand_off_handler = build_hand_off_tool(
            raw_delegate_handler,
            agent_names=list(sub_agents),
            system_prompt=orchestrator_prompt,
            user_text=lambda: runtime.voice_state.user_text,
            conversation=lambda: (runtime.voice_sources.context.get_messages()
                                  if runtime.voice_sources.context is not None else []),
            context_policy=lambda: runtime.voice_sources.policy_for_context(
                runtime.voice_sources.context),
            session_id=runtime.session_id,
            prestart=runtime.decision_prestart,
        )
        hand_off_handler = wrap_delegate_handler(
            _raw_hand_off_handler,
            gate=runtime.handoff_gate,
            session_id=runtime.session_id,
            enabled=lambda: voice_workflows_on,
            is_sensitive=_voice_is_sensitive,
        )
        if command_console_enabled:
            _plain_hand_off_handler = hand_off_handler

            async def hand_off_handler(arguments: dict) -> Any:
                # Same request-owned scope weather_delegate_handler gives
                # delegate_task; each step runs inside it.
                with weather_reuse_scope(WeatherReuseBridge(_query_native_weather)):
                    return await _plain_hand_off_handler(arguments)

    # Larry, 2026-12-22: only account details stay local, so his name,
    # timezone and remembered facts are back in the prompt. Account numbers
    # are blanked in the snapshot; its confidential binding is retained below,
    # which only the Claude subscription carries.
    memory_stats: dict = {}
    from jarvis.memory import classify_memory_context, render_memory_context
    memory_snapshot = classify_memory_context(
        redact_account_details(render_memory_context(stats=memory_stats)))
    system_prompt = build_supervisor_prompt(
        jarvis_name=settings.jarvis_name,
        user_name=settings.jarvis_user_name,
        timezone=settings.jarvis_timezone,
        units=settings.jarvis_units,
        agent_catalog=agent_catalog,
        model_catalog=render_model_catalog(), voice_catalog=catalog_summary(catalog),
        memory_context=str(memory_snapshot),
        personality=getattr(settings, "jarvis_personality", "playful"),
        voice=True,
        # U5/U6: the addendum ships only when the tool does — a prompt
        # describing an unregistered tool would invite hallucinated calls.
        ui_control=ui_control_enabled,
        status=status_enabled,
        screen=screen_enabled,
        # H3/H6 — show_commands is always registered; the clipboard half
        # of the addendum only makes sense when its tools are.
        clipboard=clipboard_enabled,
        progress=progress_enabled,
        follow_up=follow_up_enabled,
        weather=local_weather_on,
        brief=brief_on,
        orchestrator=orchestrator_on,
        fast_path=fast_path_on,
    )

    if local_ack_enabled(settings):
        runtime.foreground_requests.local_ack = LocalAcknowledgement()
        system_prompt += "\n\n" + LOCAL_ACK_GUIDANCE

    system_prompt += "\n\n" + MODEL_REQUEST_GUIDANCE

    # Sizes only: how much of the cached prompt prefix is memory.
    _logger.info(
        "memory_context_rendered chars=%d approx_tokens=%d facts=%d "
        "dropped_tier_cap=%d dropped_char_budget=%d summary_dropped=%s "
        "prompt_chars=%d",
        memory_stats.get("chars", 0), memory_stats.get("approx_tokens", 0),
        memory_stats.get("facts", 0), memory_stats.get("dropped_tier_cap", 0),
        memory_stats.get("dropped_char_budget", 0),
        memory_stats.get("summary_dropped", False), len(system_prompt),
    )

    from jarvis.bot.local_hearing import LocalFinalStop, LocalHearing
    apple_hearing = None
    hearing = getattr(client_messages, "local_hearing", None)
    runtime.local_hearing = hearing if isinstance(hearing, LocalHearing) else None
    if getattr(settings, "jarvis_stt_provider", None) == "local" and runtime.local_hearing is None:
        raise RuntimeError("Local hearing requires native loopback audio")
    if runtime.local_hearing is not None:
        if (getattr(settings, "jarvis_stt_provider", None) != "local"
                or hearing.directory != settings.jarvis_local_asr_dir):
            hearing.paired = False
        stt = hearing
    elif getattr(settings, "jarvis_stt_provider", None) == "apple":
        # WS-44: the recogniser built into macOS, in the cloud one's place.
        from jarvis.bot.apple_hearing import AppleSpeechSTTService
        stt = apple_hearing = AppleSpeechSTTService(terms=STT_KEYTERMS)
        runtime.cloud_hearing = False
    else:
        stt = DeepgramFluxSTTService(
            api_key=settings.deepgram_api_key,
            settings=DeepgramFluxSTTSettings(
                model="flux-general-en", keyterm=list(STT_KEYTERMS),
            ),
            # was True (plan Phase 5, D-004) until 2026-08-22. With
            # should_interrupt=True, Flux broadcasts an interruption on EVERY
            # StartOfTurn — at VAD level, before any transcript or speaker
            # score exists — so the speaker gate's verification never saw it:
            # the TV kept killing in-flight replies "before any audio played"
            # (26 broadcasts in one 19-minute session, 2026-08-21 logs) even
            # while every TV transcript was being correctly dropped. False
            # hands interruption duty to the ONE gated path that already
            # exists: the user-turn-start strategy below (speaker-verified
            # min-words while the bot is speaking), whose trigger makes the
            # LLMUserAggregator broadcast the interruption. Cost: barge-in now
            # fires at first transcript (~0.5s after speech starts) instead of
            # at VAD onset — an unverified interruption a TV can fire is worse
            # than a verified one that arrives half a second later.
            should_interrupt=False,
        )
    # Larry 2026-11-23: the Supervisor runs ONLY on the Claude subscription
    # (native tool route through the claude CLI). The OpenAI-compatible,
    # Google and native-Anthropic API voice services are gone, and with them
    # OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL. There is no API
    # fallback: if the subscription route cannot serve a turn, the turn fails.
    from jarvis.bot.subscription_llm import SubscriptionVoiceLLMService
    voice_route = resolve_voice_route()
    llm = request_bound_service(SubscriptionVoiceLLMService, runtime.foreground_requests)(
        resolved=voice_route,
        sources=runtime.voice_sources, session_id=runtime.session_id,
    )
    llm.ordinary_session = True
    _logger.info("supervisor_llm_service service=claude_subscription model=%s",
                 voice_route.model)
    def register_voice_tool(name: str, handler: Any) -> None:
        register_supervisor_tool(
            llm, name, handler,
            runlog_enabled=bool(getattr(settings, "jarvis_runlog_enabled", False)),
            session_id=runtime.session_id,
            weather_context=runtime.weather_context if name in {"delegate_task", "hand_off", "local_weather"} else None,
            foreground_requests=runtime.foreground_requests, sources=runtime.voice_sources,
        )

    voice_delegate_handler = weather_delegate_handler if command_console_enabled else delegate_handler
    if fast_path_on:
        _plain_voice_delegate_handler = voice_delegate_handler

        async def voice_delegate_handler(arguments: dict) -> Any:
            # Content-free: the agent name only, never the task text. Read
            # beside hand_off_decision to compare the two paths' turn times.
            _logger.info("voice_fast_path agent=%s",
                         str((arguments or {}).get("agent_name") or "?")[:40])
            return await _plain_voice_delegate_handler(arguments)

    if not orchestrator_on or fast_path_on:
        register_voice_tool("delegate_task", voice_delegate_handler)
    if orchestrator_on:
        register_voice_tool("hand_off", hand_off_handler)
    register_voice_tool("set_voice", set_voice_handler)
    register_voice_tool("remember", remember_handler)
    register_voice_tool("cost_summary", cost_summary_handler)
    if status_enabled:
        register_voice_tool("system_status", system_status_handler)
    if brief_on:
        register_voice_tool("daily_brief", daily_brief_handler)
    if ui_control_enabled:
        register_voice_tool("ui_control", ui_control_handler)
    if screen_enabled:
        register_voice_tool("view_screen", view_screen_handler)
        register_voice_tool("list_screens", list_screens_handler)
    # H3 — show_commands is registered regardless of the clipboard switch:
    # putting a command on screen instead of speaking it is useful even
    # when the return channel is off. Only the clipboard pair is gated.
    register_voice_tool("show_commands", show_commands_handler)
    if command_console_enabled:
        register_voice_tool("console_action", console_action_handler)
        if os.environ.get("JARVIS_MODEL_ROUTING_ENABLED", "0") == "1":
            register_voice_tool("model_route", model_route_handler)
    if shared_content_enabled:
        register_voice_tool("shared_content", shared_content_handler)
    if clipboard_enabled:
        register_voice_tool("clear_clipboard", clear_clipboard_handler)
        register_voice_tool("read_clipboard", read_clipboard_handler)
    if progress_enabled:
        register_voice_tool("progress_updates", progress_updates_handler)
    if follow_up_enabled:
        register_voice_tool("follow_up", follow_up_handler)
    if local_weather_on:
        register_voice_tool("local_weather", local_weather_handler)
    # WS-44: providers.build_tts is the one place JARVIS_TTS_PROVIDER is read.
    # Speech is local only: the client of the local speech service.
    tts = build_tts(
        settings,
        # MORTIMER_SESSION_MISSES_PLAN.md S9 — VOICE_ADDENDUM has forbidden
        # markdown since it was written, and on 2026-09-03 Haiku sent
        # "**Scheduler**", "**Librarian**" … to the TTS service anyway. Emphasis
        # and backticks are stripped HERE, in code, where a prompt cannot
        # be ignored. Verified against the deployment venv's pipecat 1.4.0:
        # the filter leaves prose, em-dashes, digits and quotes untouched
        # and does NOT strip "#"/"- "/"1. " list markers — those stay
        # VOICE_ADDENDUM's job. Default InputParams (code blocks and
        # tables are kept, not dropped).
        text_filters=[MarkdownTextFilter()],
    )
    # Described from the objects built above, so the app's local/cloud ring
    # shows what this session runs on rather than what .env asked for.
    def current_routes():
        # The live service, not the route it started with: the model can be
        # changed mid-session by voice.
        return voice_routes_message(
            stt=stt, voice_route=getattr(llm, "resolved", None) or voice_route, tts=tts)

    runtime.voice_routes = current_routes()
    if runtime.local_hearing is not None:
        async def notify():
            runtime.voice_routes = current_routes()
            await send_app_message(transport, runtime.voice_routes)
        hearing.notify = notify
    _logger.info("voice_routes hearing=%s thinking=%s voice=%s",
                 *(runtime.voice_routes[part]["where"] for part in ("hearing", "thinking", "voice")))

    def to_function_schema(schema: dict) -> FunctionSchema:
        fn = schema["function"]
        return FunctionSchema(
            name=fn["name"],
            description=fn["description"],
            properties=fn["parameters"]["properties"],
            required=fn["parameters"]["required"],
        )

    # The menu itself lives in jarvis/bot/tool_schemas.py so an offline
    # caller can ask for this exact configuration (EVAL_CONFIG_PARITY item
    # B). Same kill switches that decide registration below, so the model
    # can never see a tool that was not registered.
    standard_tools = [
        to_function_schema(schema)
        for schema in supervisor_tool_schemas(
            delegate_schema if (fast_path_on or not orchestrator_on) else hand_off_schema,
            hand_off_schema=hand_off_schema if fast_path_on else None,
            ui_control=ui_control_enabled,
            screen=screen_enabled,
            clipboard=clipboard_enabled,
            command_console=command_console_enabled,
            shared_content=shared_content_enabled,
            status=status_enabled,
            progress=progress_enabled,
            follow_up=follow_up_enabled,
            weather=local_weather_on,
            brief=brief_on,
        )
    ]
    system_message = {"role": "system", "content": system_prompt}
    runtime.voice_sources.bind(system_message, memory_snapshot.policy)
    runtime.weather_context.sources = runtime.voice_sources
    context = bound_context_type()(
        sources=runtime.voice_sources, messages=[system_message],
        tools=ToolsSchema(standard_tools=standard_tools),
    )
    # WS-40: record the exact voice tool menu for the capability receipt
    # (scripts/verify_claude_tool_receipts.py). Schemas only. A failure
    # here never blocks the session; the receipt check refuses on its own.
    _record_voice_tool_menu(llm, context)
    # Tier 2 (MORTIMER_VOICE_ISOLATION_TIER12_PLAN.md §4.3) — a local
    # speaker-verification gate on final transcripts. Inserted ONLY when
    # all three hold: the kill switch is on, a profile is enrolled, and the
    # embedding model actually loads from disk. Any one missing means
    # NEITHER processor is added — a half-configured gate costs nothing and
    # changes nothing, matching the fail-open discipline in jarvis/speaker.py.
    # Constructed BEFORE the aggregators because the Tier 1b turn-start
    # strategy below shares the gate's state when the gate is active.
    # F3 (MORTIMER_GATE_V2_AND_MODEL_REQUEST_PLAN.md, 2026-08-22) split
    # this block: TranscriptGate's honest-drop note needs a way to append
    # to the shared context (the same silent-append mechanism as
    # inject_silent below), which only exists once `aggregators` is
    # built. So gate/profile/encoder setup happens here, but
    # TranscriptGate itself is constructed further down, right after
    # `aggregators` — construction ORDER doesn't have to match the
    # pipeline's processor LIST order (assembled separately below).
    speaker_tap = None
    speaker_transcript_gate = None
    speaker_gate_state = None
    if speaker.enabled():
        profile = speaker.load_profile()
        encoder = speaker.Encoder()
        if profile is None:
            _logger.info("speaker_gate_inactive reason=no_profile")
        elif not encoder.load():
            _logger.info("speaker_gate_inactive reason=encoder_load_failed")
        else:
            speaker_gate_state = GateState()
            speaker_tap = SpeakerTap(speaker_gate_state, encoder, profile)
    else:
        _logger.info("speaker_gate_inactive reason=kill_switch_off")

    # Tier 1b (MORTIMER_VOICE_ISOLATION_TIER12_PLAN.md §3, REWIRED for
    # pipecat 1.4 on 2026-08-21): in 1.4 turn strategies live on the USER
    # AGGREGATOR, not PipelineTask — the plan's original
    # PipelineParams(interruption_strategies=...) path was verified against
    # a 0.0.108 install and does not exist here (the first boot died on the
    # import). min_words applies ONLY while the bot is speaking (a cough or
    # "hm" no longer interrupts TTS); when the bot is quiet, a single word
    # still starts a turn normally. When the speaker gate is active, the
    # strategy ALSO requires a passing speaker score to allow an
    # interruption (first live session: the TV never got a transcript
    # through, but it interrupted Mortimer constantly — transcripts alone
    # were the wrong boundary). Barge-in survival (2026-08-21) already
    # makes real interruptions non-destructive; this cuts spurious ones.
    if speaker_gate_state is not None:
        turn_start_strategy = SpeakerVerifiedMinWordsTurnStartStrategy(
            speaker_gate_state, min_words=2
        )
    else:
        turn_start_strategy = MinWordsUserTurnStartStrategy(min_words=2)
    async def refuse_private_turn(reply: str = PRIVATE_REPLY):
        await pusher.push(TTSSpeakFrame(reply, append_to_context=False))

    async def model_changed():
        runtime.voice_routes = current_routes()
        await send_app_message(transport, runtime.voice_routes)

    # The same message, so the voice named under the orb is the one heard.
    tts.on_voice_heard = model_changed
    if apple_hearing is not None:
        async def hearing_lost(sentence: str):
            await pusher.push(TTSSpeakFrame(sentence, append_to_context=False))

        apple_hearing.on_change = model_changed
        apple_hearing.on_lost = hearing_lost

    model_switcher = VoiceModelSwitcher(
        llm, context=lambda: runtime.voice_sources.context, changed=model_changed)

    async def answer_model_request(text: str, identity: tuple[str, str] | None = None) -> bool:
        async def send_bitcoin(payload: dict) -> None:
            request = await runtime.foreground_requests.begin_host_answer(identity)
            token = _foreground_request.set(request)
            try:
                await _brief_send(payload)
            finally:
                _foreground_request.reset(token)

        reply = await model_switcher.answer(text)
        if reply is None:
            # The brief's rule: this Mac's own app, while it is connected.
            reply = await bitcoin.answer(text, eligible=_brief_eligible, send=send_bitcoin)
        if reply is None:
            return False
        await pusher.push(TTSSpeakFrame(reply, append_to_context=False))
        return True

    runtime.model_request = answer_model_request

    if runtime.local_hearing is not None:
        hearing.holder = runtime.sensitive_turn
        hearing.refuse = refuse_private_turn
        if isinstance(llm, FrameProcessor) and isinstance(tts, FrameProcessor):
            hearing.timing.install(llm, tts, runtime.foreground_requests, _foreground_request.get)
        if speaker_gate_state is not None:
            hearing.verifier = (speaker_gate_state, encoder, profile)
        elif speaker.enabled():
            hearing.paired = False
            hearing.unavailable = "Local speaker verification unavailable"

    aggregators = OrdinaryAggregators(
        context, requests=runtime.foreground_requests, holder=runtime.sensitive_turn, refuse=refuse_private_turn,
        model_request=answer_model_request,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[turn_start_strategy],
                # Both on-device recognisers send finished words only after
                # the VAD stop window, so those words end the turn.
                stop=([LocalFinalStop()] if runtime.local_hearing is not None
                      or apple_hearing is not None else None),
            ),
        ),
    )
    # H4/H5 — hand the user aggregator to the clipboard injector built
    # above. Set here because the tools are registered before this line.
    _context_holder["user"] = aggregators.user()

    # MORTIMER_VOICE_WORKFLOWS_PLAN.md D5/D6 — the user hook and the reply
    # guard. The correction note uses the same silent-append channel as
    # inject_late_result, including its in-flight deferral: a context push
    # mid-delegation makes the model answer around a hole (2026-09-05).
    async def _reply_guard_correction(note_text: str) -> None:
        message = runtime.voice_sources.append(aggregators.user(), note_text)
        runtime.voice_state.notes.append(message)
        if foreground_delegation_count():
            _logger.info("reply_guard_correction_deferred_inflight delegations=%d",
                         foreground_delegation_count())
            return
        await aggregators.user().push_context_frame()

    voice_injector = VoiceWorkflowInjector(
        runtime.voice_state,
        inject_enabled=voice_workflows_on,
        gate=runtime.handoff_gate,   # D-L5: an explicit ask opens show_commands
    )
    reply_guard = ReplyGuard(
        runtime.voice_state,
        mode=reply_guard_mode,
        on_correct=_reply_guard_correction,
        session_id=runtime.session_id,
        is_sensitive=_voice_is_sensitive,
    )
    _logger.info("voice_workflows enabled=%s reply_guard=%s",
                 voice_workflows_on, reply_guard.mode)

    # F3 — now that `aggregators` exists, finish constructing the gate:
    # its honest-drop note appends to the SAME shared context
    # inject_silent (below, in run_session) uses — a plain
    # add_messages() call, never push_context_frame(), so a drop note
    # surfaces on the next real turn instead of an unprompted spoken
    # reply. Only built when the gate is actually active (speaker_gate_
    # state is not None); a disabled/half-configured gate still costs
    # nothing.
    if speaker_gate_state is not None:
        async def _inject_speaker_drop_note(text: str) -> None:
            runtime.voice_sources.append(aggregators.user(), text)

        speaker_transcript_gate = TranscriptGate(
            speaker_gate_state,
            lambda message: send_app_message(transport, message),
            profile_loaded=True,
            inject=_inject_speaker_drop_note,
        )
        _logger.info("speaker_gate_active threshold=%.2f", speaker.threshold())
    # TranscriptObserver (run_session) filters persisted USER lines through
    # this: a gated pipeline must never write a dropped speaker's words to
    # the conversations table (the memory sweep folds that table into
    # long-term memory — observed live 2026-08-21: TV dialogue persisted).
    runtime.speaker_gate = speaker_transcript_gate
    # C7-py: the spoken bare-yes check sits last before the aggregator, so it
    # becomes the one input source ForegroundRequests and TranscriptObserver
    # count each transcript on (they must see only what the model receives).
    bare_yes_gate = None
    if runtime.approvals is not None:
        async def _speak_fixed(text: str) -> None:
            await pusher.push(TTSSpeakFrame(text=text))

        bare_yes_gate = BareYesGate(
            runtime.approvals, is_sensitive=_voice_is_sensitive,
            offer_pending=lambda: runtime.pending_content_offer is not None,
            speak=_speak_fixed)
    runtime.transcript_source = bare_yes_gate or speaker_transcript_gate
    runtime.foreground_requests.install(
        bare_yes_gate or speaker_transcript_gate or stt, aggregators.user(), aggregators.assistant())

    transcript = TranscriptLogger(session_id=runtime.session_id)
    runtime.interruption_passed.source = transcript

    pipeline_steps = [
        transport.input(),
    ]
    if client_messages is not None:
        pipeline_steps.append(client_messages)
    if runtime.local_hearing is None:
        pipeline_steps += [
            # stop_secs 2.5 (default 0.2): wiring tuning so a mid-sentence pause
            # (~2 s) does not trigger the local smart-turn analyzer to close the
            # turn early (Phase 4 acceptance item 11; recorded in DEVIATIONS.md
            # D-010). Turn end is decided by pipecat's TurnAnalyzer on VAD stop,
            # so the VAD stop window is the lever — Flux EOT only finalizes
            # transcripts, which accumulate harmlessly mid-turn.
            # WS-44 item F: the 2.5 default is now JARVIS_VAD_STOP_SECS
            # (jarvis/config.py validates 0.3-5.0; 0.2 and below split turns).
            VADProcessor(vad_analyzer=SileroVADAnalyzer(params=VADParams(
                stop_secs=vad_stop_secs(settings)))),
        ]
        if speaker_tap is not None:
            pipeline_steps.append(speaker_tap)
    pipeline_steps.append(stt)
    if speaker_transcript_gate is not None:
        pipeline_steps.append(speaker_transcript_gate)
    if bare_yes_gate is not None:
        pipeline_steps.append(bare_yes_gate)
    pipeline_steps.extend([
        aggregators.user(),
        runtime.weather_context,
        voice_injector,
        llm,
        reply_guard,
        transcript,
        *([runtime.foreground_requests.local_ack] if runtime.foreground_requests.local_ack else []),
        tts,
        transport.output(),
        aggregators.assistant(),
    ])
    pipeline = Pipeline(pipeline_steps)
    return pipeline, llm, aggregators, pusher


def build_task(pipeline: Pipeline, llm: Any, observers: list) -> PipelineTask:
    return PipelineTask(
        pipeline,
        # Phase 0 step 1 — required for UsageMetricsObserver to ever see a
        # frame; confirmed 2026-09-01 no other consumer in this repo
        # depended on these being off.
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        observers=observers,
        # Mortimer's text once (2026-09-30): the client builds the thread
        # from bot-llm-text; see rtvi_observer_params.
        rtvi_observer_params=rtvi_observer_params(llm),
    )


def _wrap_rtvi(message: dict) -> dict:
    """D-005: client-js 1.13 drops data-channel messages that are not
    rtvi-ai labeled, so app payloads are wrapped in a server-message
    envelope. The payload itself keeps the locked shape."""
    return {
        "id": str(uuid.uuid4()),
        "label": "rtvi-ai",
        "type": "server-message",
        "data": message,
    }


def _unwrap_client_message(message: Any) -> dict | None:
    """D-005: normalize inbound client messages to the locked raw shape.

    Accepts the locked shape ({"type": "voice/set", ...}) verbatim, plus the
    client-js RTVI envelope ({"type": "client-message",
    "data": {"t": <type>, "d": {...}}}) — client-js 1.13 has no raw
    sendAppMessage, its sendClientMessage always wraps.
    """
    if not isinstance(message, dict):
        return None
    if message.get("type") == "client-message":
        data = message.get("data")
        if not isinstance(data, dict):
            return None
        msg_type = data.get("t")
        payload = data.get("d")
        if not isinstance(msg_type, str):
            return None
        return {"type": msg_type, **(payload if isinstance(payload, dict) else {})}
    return message


def _prepare_app_message(message: dict, origin_request_id: str | None = None) -> dict:
    """The one envelope path for server->client app messages: tag a display
    payload with the foreground request id, then wrap it for RTVI.

    ``origin_request_id`` is used instead of the context variable when given;
    only the composer's emit helpers pass it (the closing revision of an
    answer pushed out by the cap belongs to another request, 1.5 rule 10).
    """
    if message.get("type") == "display" and isinstance(message.get("display"), dict):
        payload = dict(message["display"])
        payload.pop("origin_request_id", None)
        if origin_request_id is not None:
            payload["origin_request_id"] = origin_request_id
            _logger.info("display_dispatch request_id=%s explicit_origin=1", origin_request_id)
        elif (request := _foreground_request.get()) is not None:
            payload["origin_request_id"] = request.request_id
            _logger.info("display_dispatch request_id=%s request_sequence=%d",
                         request.request_id, request.sequence)
        message = {**message, "display": payload}
    return _wrap_rtvi(message)


async def send_app_message(transport: Any, message: dict, origin_request_id: str | None = None) -> None:
    """Server->client app message, on whichever transport is running.

    Both cases go through ``transport.output()``: the data channel on
    SmallWebRTC, a protobuf message frame on the WebSocket. Keep it that
    way -- this is the one sender, and parity between the two client
    paths rests on it (docs/acceptance/adaptive-interface/C6-parity.md).

    It cannot report a failed send: pipecat swallows the error and logs its
    text. Callers that must know a send failed, and must not have its text
    logged (the brief), use ``send_app_message_checked``.
    """
    await transport.output().send_message(
        OutputTransportMessageUrgentFrame(
            message=_prepare_app_message(message, origin_request_id)))


async def send_voice_current(transport: Any, voice_switcher: Any) -> None:
    """Tell the app which voice the session speaks with now. The one
    `voice/current` sender: the voice/set handler and the set_voice tool
    both use it. The id is read when the message is built, so it is the
    switcher's state at that moment and not a value carried from earlier."""
    await send_app_message(transport, {
        "type": "voice/current", "voice": voice_switcher.current})


async def send_app_message_checked(transport: Any, message: dict) -> None:
    """Like ``send_app_message`` (same envelope) on the WebSocket transport,
    but raises ``CheckedSendError`` with a fixed reason code when the frame
    could not be written, and logs no exception text."""
    await send_frame_checked(
        transport, OutputTransportMessageUrgentFrame(message=_prepare_app_message(message)))


async def run_session(transport: Any, webrtc_connection: Any = None,
                      client_messages: Any = None, *, personality_trial=None) -> None:
    """Build per-connection resources and run the pipeline to completion.

    ``webrtc_connection`` is the SmallWebRTC case's connection object (its
    app-message event is the client-message receive path there);
    ``client_messages`` is the WebSocket case's ``ClientMessageProcessor``
    (native-audio plan D7), placed after ``transport.input()`` and bound to
    the same two handlers. A session has one or the other.
    """
    if personality_trial is not None:
        # Host-only launch path. Network transports never select a trial.
        from jarvis.bot.personality_trial import PersonalityTrial
        if (type(personality_trial) is not PersonalityTrial or transport is not None
                or webrtc_connection is not None or client_messages is not None):
            raise ValueError("a personality trial requires its isolated launcher")
        await personality_trial.run()
        return

    # MORTIMER_SESSION_MISSES_PLAN.md S3 — Deepgram Flux streams for the
    # whole connection and emits no usage metric, so the session's
    # wall-clock is what the teardown below bills as streamed audio.
    session_started = time.monotonic()
    settings = load_settings()
    bridge_settings_to_env(settings)
    run_migrations()
    # Enable INFO root logging so registry/subagent lifecycle lines
    # (mcp_server_started, subagent_done, turn_complete) reach logs/bot.log.
    setup_logging()

    # Run-logging plan D10/§5.8: retention pruning runs once at startup —
    # outside the latency-critical per-turn path, guaranteed to happen
    # regularly, no scheduler needed. Best-effort; a failure here must
    # never block the bot from starting.
    try:
        prune_counts = prune_runlog(settings.jarvis_runlog_retention_days)
        _logger.info(
            "runlog_prune runs_deleted=%d dirs_deleted=%d",
            prune_counts["runs_deleted"], prune_counts["dirs_deleted"],
        )
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("runlog_prune_failed", exc)

    # MORTIMER_LLM_COUNCIL_V2_PLAN.md V11: council retention pruning, same
    # startup moment and best-effort shape as the runlog prune above.
    try:
        council_prune_counts = prune_council(settings.jarvis_council_retention_days)
        _logger.info(
            "council_prune rounds_deleted=%d dirs_deleted=%d",
            council_prune_counts["rounds_deleted"], council_prune_counts["dirs_deleted"],
        )
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("council_prune_failed", exc)

    # MORTIMER_AGENT_TRUST_PLAN.md D16: reconcile orphaned runs at the same
    # startup moment as the retention prune above — nothing is `running`
    # in this process yet, so any row still marked `running` from a
    # previous, now-dead process is definitionally orphaned. Best-effort,
    # same as the prune call: must never block the bot from starting.
    try:
        orphaned_count = reconcile_orphaned_runs()
        if orphaned_count:
            _logger.info("runlog_reconcile_orphaned count=%d", orphaned_count)
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("runlog_reconcile_orphaned_failed", exc)

    # MORTIMER_KEY_VALIDITY_PLAN.md K4: probe every configured model
    # credential once, on a daemon thread, at the same startup moment as the
    # prunes above. Detached rather than awaited for the same reason the
    # council's shadow pass is (V7): a measurement must never delay the
    # thing being measured. Boot proceeds immediately; verdicts land a few
    # seconds later and are read at delegation time, so the first run of a
    # session may legitimately see `unknown` — which is not `unusable`.
    try:
        from jarvis import keyhealth

        if keyhealth.start_background_probe() is not None:
            _logger.info("key_health_probe_started")
        # Status spec T3.3: re-probe keys that are not ok every 10 minutes.
        # A process singleton, so every session after the first is a no-op.
        keyhealth.start_refresh_loop()
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("key_health_probe_start_failed", exc)

    # MORTIMER_SKILL_LIBRARY_PLAN.md Part G: prune retained screen-vision
    # diagnostic images, same startup moment and same best-effort shape as
    # the two prunes above. This is what makes the retention window real
    # rather than promised — a low-confidence capture kept for
    # troubleshooting cannot outlive JARVIS_SCREEN_RETENTION_HOURS even if
    # nothing else ever runs.
    try:
        from mcp_servers.mcp_screen.logic import prune_screen_logs

        pruned_screens = prune_screen_logs()
        if pruned_screens:
            _logger.info("screen_logs_pruned count=%d", pruned_screens)
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("screen_prune_failed", exc)

    # MORTIMER_MEMORY_AUTOCONSOLIDATION_PLAN.md A1/A2/A4/A5: same startup
    # moment and same detached-thread shape as the key-health probe above
    # — a memory cleanup pass must never delay boot, and its one small
    # model call (batched contradiction + audience classification) has no
    # business happening on the latency-critical path.
    try:
        from jarvis import memory_sweep

        if memory_sweep.start_background_sweep() is not None:
            _logger.info("memory_sweep_started")
    except Exception as exc:  # noqa: BLE001 — must never block startup
        _log_best_effort_failure("memory_sweep_start_failed", exc)

    # Status spec T3.1 Step 0 — TEMPORARY: the process-scoped registry is
    # valid only if every session runs on the same event loop. Compare this
    # line across two connects on the Mac; remove once Step 0 is recorded.
    _logger.info("session_loop_id id=%d", id(asyncio.get_running_loop()))
    # Status spec T3.1 (L11): one registry per PROCESS. The first session
    # starts it; later sessions reuse it, so a reconnect no longer respawns
    # every MCP child and a detached run never loses its tools to teardown.
    # `SkillRegistry` is this module's name so tests that monkeypatch
    # bp.SkillRegistry still control what gets built.
    registry_is_shared = shared_enabled()
    if registry_is_shared:
        registry = await get_shared_registry(
            REPO_ROOT / "config" / "mcp_servers.yaml", factory=SkillRegistry)
    else:
        registry = SkillRegistry(REPO_ROOT / "config" / "mcp_servers.yaml")
        await registry.start()
    runtime = Runtime(settings=settings, registry=registry,
                      session_id=str(uuid.uuid4()))
    print(f"[session] {runtime.session_id}", flush=True)
    skill_runtime_task: asyncio.Task | None = asyncio.create_task(
        run_skill_runtime_reporter(registry, runtime.session_id),
        name="skill-runtime-inventory",
    )

    # T4a K3 — publish the session's flag object into the context so
    # delegated sub-agent tasks (jarvis/runlog/store.py) can read it. Set
    # once per session; the object is mutated, never replaced.
    current_sensitive_turn.set(runtime.sensitive_turn)

    try:
        catalog = load_voice_catalog()
        if client_messages is not None:
            # Native-audio plan D7: on the WebSocket transport client app
            # messages arrive as InputTransportMessageFrame in the pipeline;
            # the processor is bound to the handlers below once they exist.
            pipeline, llm, aggregators, pusher = build_pipeline(
                transport, runtime, client_messages=client_messages)
        else:
            pipeline, llm, aggregators, pusher = build_pipeline(transport, runtime)
        # build_pipeline creates the switcher; the fallback covers a caller
        # that supplies its own pipeline.
        voice_switcher = runtime.voice_switcher or _voice_switcher(
            catalog, pusher, runtime.settings)
        from jarvis.bot.skill_creator_dispatch import register_session
        from jarvis.tenant import current_user_id

        if callable(runtime.skill_creator_dispatcher):
            register_session(
                runtime.session_id, current_user_id(), runtime.skill_creator_dispatcher,
            )
            runtime.skill_creator_dispatch_registered = True
        # The console handlers below must use the very objects build_pipeline()
        # created: its console tool waits on console_waiters and reads
        # console_ready / console_inventory_revision, which these handlers set.
        console_generation = runtime.console_generation
        vision_profile = runtime.shared_content_profile
        command_console_enabled = runtime.command_console_enabled
        console_ready = runtime.console_ready
        console_inventory_revision = runtime.console_inventory_revision
        console_waiters = runtime.console_waiters
        async def inject_silent(text: str) -> None:
            # Phase 3: interruption notice. Unlike inject_context (greeting,
            # reminders), this does NOT call push_context_frame() — it only
            # appends to the shared context so the note surfaces naturally on
            # the next real user turn instead of triggering an immediate,
            # unprompted spoken reply.
            runtime.voice_sources.append(aggregators.user(), text)

        async def handle_voice_consent(text: str) -> bool:
            """Consume only an exact final user phrase for a pending offer."""
            decision = parse_voice_consent(text)
            pending = runtime.pending_content_offer
            if decision is None or pending is None:
                return False
            if time.monotonic() >= float(pending.get("expires_at", 0)):
                offer = pending.get("message")
                if isinstance(offer, dict):
                    runtime.shared_content_routes.pop(str(offer.get("batch_id", "")), None)
                runtime.pending_content_offer = None
                return True
            offer = pending.get("message")
            if not isinstance(offer, dict):
                runtime.pending_content_offer = None
                return True
            runtime.pending_content_offer = None
            if not decision:
                runtime.shared_content_routes.pop(str(offer.get("batch_id", "")), None)
            await send_app_message(transport, {
                "type": "input/consent", "version": 1,
                "session_id": runtime.session_id,
                "generation": runtime.console_generation,
                "request_id": str(uuid.uuid4()),
                "batch_id": str(offer.get("batch_id", "")),
                "approved": decision,
                "user_turn_id": str(uuid.uuid4()),
            })
            return True

        # D-007: user-side transcript logging lives in a task observer because
        # pipecat 1.4's user aggregator consumes TranscriptionFrame; the locked
        # 9-processor order is unchanged. InterruptionNotifier is a task
        # observer for the same reason: BotStartedSpeakingFrame/
        # BotStoppedSpeakingFrame are born downstream of the TTS service.
        # G12 — a small task observer feeding ProgressWatcher's "don't speak
        # over anyone" suppression; same D-007/Phase-3 pattern
        # InterruptionNotifier already uses (BotStartedSpeakingFrame/
        # BotStoppedSpeakingFrame are born downstream of the TTS service).
        speaking_tracker = SpeakingStateTracker()
        # MORTIMER_SESSION_MISSES_PLAN.md S6-S8 — rewrites a barge-in
        # late-result note in place once relayed (see late_result.py).
        # Constructed here so inject_late_result below can arm it; the
        # settings flag is the kill switch.
        late_neutralizer = LateResultNeutralizer(
            enabled=settings.jarvis_late_result_neutralize_enabled, sources=runtime.voice_sources,
            awaiting_tools=lambda: getattr(llm, "awaiting_tool_results", False) is True,
        )
        observers = [
            TranscriptObserver(runtime.session_id, only_from=runtime.transcript_source,
                               on_consent=handle_voice_consent,
                               may_persist=lambda text: public_utterance(text, runtime.sensitive_turn).level == "approved_external"),
            InterruptionNotifier(
                inject_silent,
                enabled=settings.jarvis_interruption_notice_enabled,
            ),
            speaking_tracker,
            # 2026-09-01 (MORTIMER_OPTIMIZATION_PLAN.md Phase 0, step 1):
            # supervisor-rung cost ledger. See jarvis/bot/usage_watcher.py
            # for why this is a MetricsFrame observer rather than a patch
            # on OpenAILLMService/Orchestrator directly.
            UsageMetricsObserver(
                rung="supervisor",
                # The subscription voice service records its own LLM usage
                # (record_execution_result); this observer keeps TTS usage.
                provider="subscription",
                session_id=runtime.session_id,
                default_model=getattr(llm, "resolved", None) and llm.resolved.model or "",
                # S2 — the labels for the TTS provider the session was
                # built with (jarvis/bot/providers.py). A voice switched
                # mid-session keeps the starting provider's label.
                tts_provider=tts_usage_labels(settings)[0],
                tts_default_model=tts_usage_labels(settings)[1],
            ),
            late_neutralizer,
            WeatherContextRelayObserver(runtime.weather_context, llm),
            runtime.interruption_passed,
        ]
        if os.environ.get("JARVIS_DEBUG_OBSERVER"):
            # Temporary diagnostic: print every function-call frame hop with
            # timestamps to find where post-result frames stall.
            from pipecat.frames.frames import (
                FunctionCallInProgressFrame,
                FunctionCallResultFrame,
            )
            from pipecat.observers.base_observer import BaseObserver

            class _FnFrameProbe(BaseObserver):
                async def on_push_frame(self, data) -> None:
                    if isinstance(
                        data.frame,
                        (FunctionCallInProgressFrame, FunctionCallResultFrame),
                    ):
                        src = type(data.source).__name__ if data.source else "?"
                        dst = (
                            type(data.destination).__name__
                            if data.destination else "?"
                        )
                        print(
                            f"[FNPROBE] {type(data.frame).__name__} "
                            f"{src}->{dst} dir={data.direction}",
                            flush=True,
                        )

            observers.append(_FnFrameProbe())
        task = build_task(pipeline, llm, observers)
        pusher.bind(task)

        client_connected = {"value": False}
        local_notice_peer = False

        # The greeting waits for the pipeline to start as well as for the
        # client (jarvis/bot/connect_greeting.py): pushed from
        # on_client_connected alone it arrived before the StartFrame and was
        # dropped on every connect since at least 2026-09-11.
        async def _send_greeting() -> None:
            runtime.voice_sources.append(aggregators.user(), CONNECT, policy=HOST_PUBLIC)
            await aggregators.user().push_context_frame()
            # Persisted notices belong only to the local client. A remote or
            # unidentified peer must leave its outbox intact for the Mac.
            if local_notice_peer and runtime.alive:
                async def queue_notice(text):
                    if not runtime.alive:
                        raise ConnectionError("notice recipient disconnected")
                    await pusher.push(TTSSpeakFrame(text=text, append_to_context=False))

                await notices.queue_local_playback(queue_notice)

        greeting = ConnectGreeting(_send_greeting)

        @task.event_handler("on_pipeline_started")
        async def _on_pipeline_started(_task: Any, _frame: Any) -> None:
            await greeting.pipeline_started()

        @transport.event_handler("on_client_connected")
        async def on_client_connected(transport: Any, client: Any) -> None:
            nonlocal local_notice_peer
            local_notice_peer = (client_messages is not None and
                                 getattr(getattr(client, "client", None), "host", None)
                                 in BRIEF_LOOPBACK_PEERS and loopback_speech_url(local_tts_url(settings)))
            print("[session] client connected", flush=True)
            client_connected["value"] = True
            await send_app_message(transport, {
                "type": "voice/catalog",
                "voices": catalog["voices"],
                # The catalog id of the voice this session speaks with, or
                # the raw local voice id when no entry has it.
                "current": voice_switcher.current,
            })
            if runtime.voice_routes:
                await send_app_message(transport, runtime.voice_routes)
            if runtime.local_hearing is not None:
                runtime.local_hearing.start_listening(runtime.local_hearing.notify)
            if command_console_enabled:
                await send_app_message(transport, console_hello(
                    session_id=runtime.session_id,
                    generation=console_generation,
                    actions=sorted(ALLOWED_ACTIONS),
                    input_profile=vision_profile if shared_content_enabled else None,
                ))
            # Review finding 5(b) (#86): this session now receives late
            # results whose own session has ended.
            notices.set_live_session(runtime.session_id, inject_late_result)
            await greeting.client_connected()

        @transport.event_handler("on_client_disconnected")
        async def on_client_disconnected(transport: Any, client: Any) -> None:
            # Review finding 5(a): first, before anything can await — a late
            # result landing from here on must not reach this pipeline.
            runtime.alive = False
            if runtime.local_hearing is not None:
                await runtime.local_hearing.close()
            notices.clear_live_session(runtime.session_id)
            print("[session] client disconnected", flush=True)
            # Status spec P7: reconnect-churn data, no behaviour change.
            _logger.info("%s", session_disconnect_line(
                runtime.session_id, time.monotonic() - session_started,
                "webrtc" if webrtc_connection is not None else "ws", client))
            client_connected["value"] = False
            # End the pipeline task so `await runner.run(task)` returns and the
            # finally block below actually runs. Without this the task blocks
            # forever after the client goes away: the session's memory fold-in
            # never happens (facts/observations are lost until process exit,
            # and only for the last session) and RemindersWatcher leaks one
            # polling task per connection. One PipelineTask is built per
            # WebRTC connection (jarvis/bot/bot.py builds a fresh transport
            # and calls run_session per connection), so cancelling here ends
            # only this session — a reconnect gets a new pipeline.
            await task.cancel()

        async def inject_context(text: str) -> None:
            # D-008: same 1.4 context-injection pattern as the greeting.
            runtime.voice_sources.append(aggregators.user(), text)
            await aggregators.user().push_context_frame()

        async def inject_late_result(text: str) -> bool:
            # Status spec T3.2: False — without touching the pipeline — once
            # the session is tearing down; delegate.py then puts the result
            # in the notice outbox. True once the note is in the context.
            if not runtime.alive:
                return False
            # MORTIMER_SESSION_MISSES_PLAN.md S6: same channel as
            # inject_context, but the note is registered with the
            # neutralizer so its imperative dies with the relay turn. The
            # dict handed to add_messages is the one the neutralizer later
            # rewrites — pipecat's LLMContext keeps the caller's objects.
            message = {"role": "user", "content": str(text)}
            runtime.voice_sources.bind(message, text_policy(text))
            late_neutralizer.arm(message)
            runtime.weather_context.arm_late_note(message)
            aggregators.user().add_messages([message])
            # 2026-09-05 — do NOT force a turn while a tool call is still
            # outstanding. Pushing a context frame mid-delegation makes the
            # model answer with a hole where the pending result belongs, and
            # on 09-05 it re-issued a librarian store it had announced 0.8 s
            # earlier: one request, two delegate_task calls, notes #22 and
            # #23. The message is already in the context, so the generation
            # that the in-flight call's own completion triggers carries it —
            # later, but exactly once.
            if foreground_delegation_count():
                _logger.info(
                    "late_result_deferred_inflight delegations=%d",
                    foreground_delegation_count(),
                )
                return True
            await aggregators.user().push_context_frame()
            return True

        # Barge-in survival — install the late-delivery hook the delegate
        # tool uses for results whose voice turn was cancelled. Same
        # context channel the reminders watcher speaks through: the result
        # arrives as a context note and Mortimer reports it on its own
        # initiative, exactly like a due reminder — once (S6-S8).
        runtime.late_delivery["fn"] = inject_late_result

        # W12 — one-shot follow-ups come due through the same channel as a
        # late result: deferred while a delegation is in flight, neutralized
        # once relayed, refused (False) once the session is tearing down.
        follow_ups = None
        if follow_ups_enabled():
            follow_ups = FollowUps(inject_late_result, speaking_tracker.is_busy)
            runtime.timing["follow_ups"] = follow_ups

        watcher = RemindersWatcher(
            runtime.registry,
            inject=inject_context,
            is_connected=lambda: client_connected["value"],
        )
        watcher.start()

        # GC5 (gap-closure plan, 2026-09-04) -- degraded-mode notice, read
        # exactly where JARVIS_PROGRESS_UPDATES_ENABLED is read below.
        # Default true; runtime.keyhealth_notice stays None when off, so
        # the finally block's guard skips it cleanly.
        if os.environ.get("JARVIS_KEYHEALTH_NOTICE_ENABLED", "").strip().lower() not in (
            "false", "0", "no", "off",
        ):
            runtime.keyhealth_notice = KeyHealthNotice(
                inject=inject_context,
                agents=list(runtime.sub_agents.values()),
                is_connected=lambda: client_connected["value"],
            )
            runtime.keyhealth_notice.start()

        # Reliable-memory plan D2: periodic mid-session fold-in, so an
        # unclean disconnect loses at most one sweep interval instead of
        # everything discussed. The end-of-session call below remains — it
        # is the last sweep, covering anything since the watcher's last tick.
        memory_watcher = MemorySweepWatcher(
            settings, runtime.session_id, settings.jarvis_memory_sweep_interval_s,
            automation_handler=(ConfiguredMemoryClassifier(settings)
                                if getattr(settings, "jarvis_memory_automation_enabled", False)
                                else None),
        )
        memory_watcher.start()

        # F4 (MORTIMER_CONFIRMATION_AND_CAPABILITY_PLAN.md): a background
        # plan/review job finishes in the SIDECAR, which has no voice. The
        # watcher polls it and announces completion once, pushing the
        # finished document through the existing display pipeline
        # (display.py's plan_ready pseudo-tool). Kill switch:
        # JARVIS_PLAN_WATCHER_ENABLED=false.
        plan_watcher = None
        if os.environ.get("JARVIS_PLAN_WATCHER_ENABLED", "").strip().lower() not in (
            "false", "0", "no",
        ):
            async def _speak_plan(text: str) -> None:
                from pipecat.frames.frames import TTSSpeakFrame
                await pusher.push(TTSSpeakFrame(text=text))

            async def _push_plan_display(payload: dict) -> None:
                for item, origin in _compose_display_items(runtime.display_composer, payload):
                    await _send_display(transport, item, origin)

            plan_watcher = PlanWatcher(
                speak=_speak_plan,
                push_display=_push_plan_display,
                is_connected=lambda: client_connected["value"],
            )
            plan_watcher.start()

        # MORTIMER_SITE_RESEARCH_AND_COMPARISON_PLAN.md R7 — same rationale
        # as plan_watcher above: a background site comparison finishes in
        # the sidecar, which has no voice. Kill switch:
        # JARVIS_RESEARCH_WATCHER_ENABLED=false (independent of R10's
        # JARVIS_RESEARCH_ENABLED, which disables the feature itself).
        research_watcher = None
        if os.environ.get("JARVIS_RESEARCH_WATCHER_ENABLED", "").strip().lower() not in (
            "false", "0", "no",
        ):
            async def _speak_research(text: str) -> None:
                from pipecat.frames.frames import TTSSpeakFrame
                await pusher.push(TTSSpeakFrame(text=text))

            async def _push_research_display(payload: dict) -> None:
                for item, origin in _compose_display_items(runtime.display_composer, payload):
                    await _send_display(transport, item, origin)

            research_watcher = ResearchWatcher(
                speak=_speak_research,
                push_display=_push_research_display,
                is_connected=lambda: client_connected["value"],
                layout_hints=runtime.display_composer is not None,
            )
            research_watcher.start()

        # G12 (MORTIMER_SESSION_GAPS_AND_SELFEDIT_CONVERGENCE_PLAN.md) —
        # verbal "still working" pings every 30s while a delegation or
        # self-edit run is in flight. Kill switch:
        # JARVIS_PROGRESS_UPDATES_ENABLED=false.
        progress_watcher = None
        if progress_updates_enabled():
            async def _speak_progress(text: str) -> None:
                from pipecat.frames.frames import TTSSpeakFrame
                await pusher.push(TTSSpeakFrame(text=text))

            progress_watcher = ProgressWatcher(
                speak=_speak_progress,
                is_connected=lambda: client_connected["value"],
                is_speaking=speaking_tracker.is_busy,
                session_id=runtime.session_id,
            )
            progress_watcher.start()
            runtime.timing["progress"] = progress_watcher  # W12: progress_updates

        # ---- C7-py: typed requests and approvals (contract sections 2 and 3) ----
        async def start_typed_turn_bound(text: str, tag: str) -> bool:
            return await start_typed_turn(runtime, pusher, aggregators, text, tag)

        async def _send_typed_reply(message: dict) -> None:
            await send_app_message(transport, message)

        async def _speak_fixed_line(text: str) -> None:
            await pusher.push(TTSSpeakFrame(text=text))

        async def _note_decline_silently(text: str) -> None:
            # The silent append the speaker gate's drop note uses: a plain
            # context append, never push_context_frame, so a decline starts no
            # model run and nothing is spoken (contract 3.8).
            runtime.voice_sources.append(aggregators.user(), text)

        typed_session = TypedRequestSession(
            session_id=runtime.session_id, generation=runtime.console_generation,
            send=_send_typed_reply, start_turn=start_typed_turn_bound, speak=_speak_fixed_line,
            note=_note_decline_silently,
            is_alive=lambda: runtime.alive, is_sensitive=_voice_is_sensitive,
            book=runtime.approvals, typed_enabled=typed_request_flag_enabled(),
            offer_pending=lambda: runtime.pending_content_offer is not None)
        typed_tasks: set[asyncio.Task] = set()

        def _spawn_typed(coro: Any, failed: str = "typed_request_handler_failed") -> None:
            # Detached on purpose: on the WebSocket this handler runs on the
            # client-message processor's input task, which must stay free to
            # carry the very InterruptionFrame start_typed_turn waits for.
            async def guarded() -> None:
                try:
                    await coro
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    _logger.warning("%s", failed)
            task = asyncio.create_task(guarded())
            typed_tasks.add(task)
            task.add_done_callback(typed_tasks.discard)

        async def handle_turn_typed(message: Any) -> None:
            msg = _unwrap_client_message(message)
            if msg is None or msg.get("type") != TURN_TYPED:
                return
            _spawn_typed(typed_session.handle_turn(msg))

        async def handle_approval_decide(message: Any) -> None:
            msg = _unwrap_client_message(message)
            if msg is None or msg.get("type") != APPROVAL_DECIDE:
                return
            _spawn_typed(typed_session.handle_decide(msg))

        # No lock of its own here: the switcher runs one switch at a time,
        # in arrival order, for this handler and the set_voice tool alike.
        # A second lock in front of it made a later voice/set wait outside
        # the switcher's queue while a set_voice call that arrived after it
        # went in ahead, so the request that arrived last could lose (review
        # of PR #507). The replies need no lock: voice/current reads the
        # switcher's state when it is sent, so the last one sent names the
        # voice in effect.
        async def handle_voice_set(message: Any) -> None:
            msg = _unwrap_client_message(message)
            if msg is None or msg.get("type") != "voice/set":
                return
            _log_client_app_message_received("voice/set")
            # Detached, like a typed turn: on the WebSocket this handler runs
            # on the client-message processor, directly after
            # transport.input(), and the switch waits on the speech service
            # (up to 2 s a request). Awaited here it would hold every
            # microphone frame behind it. Session teardown cancels it.
            _spawn_typed(_apply_voice_set(str(msg.get("voice", ""))),
                         failed="voice_set_handler_failed")

        async def _apply_voice_set(query: str) -> None:
            # The same switch the set_voice tool uses. It asks the local
            # speech service first and changes nothing on a refusal.
            try:
                result = await voice_switcher.switch(query)
            except Exception:
                # The switch failed outright. The app's picker shows only
                # what the bot reports, so it is still told the voice in use
                # (unchanged); _spawn_typed then logs voice_set_handler_failed.
                await send_voice_current(transport, voice_switcher)
                raise
            if result.reason in ("not_offered", "unusable"):
                # A known voice the service will not speak: say the fixed
                # sentence (no model). Not attempted when the speech service
                # itself is not answering, since it could not be spoken, and
                # not for an unknown id (silent, as before).
                await pusher.push(TTSSpeakFrame(text=result.message))
            # Reply on failure too (unchanged id), so the picker shows the
            # voice actually in use.
            await send_voice_current(transport, voice_switcher)

        async def handle_ui_noop(message: Any) -> None:
            """MORTIMER_VOICE_UI_PLAN.md U2 — the hybrid feedback's spoken
            half. When a ui_control command changed nothing client-side
            (drawer already open, wake sidecar unavailable), the client
            sends {"type": "ui/noop", "reason": "<sentence>"} and the bot
            speaks the reason VERBATIM via TTSSpeakFrame — deliberately
            NOT through the LLM: the tool call already returned "ok" and
            the Supervisor's turn is over by the time the no-op is
            detected, so canned TTS is immediate, deterministic, and
            costs no tokens. No LLM involvement also means this path can
            never trigger further tool calls (no feedback loop)."""
            msg = _unwrap_client_message(message)
            if msg is None or msg.get("type") != "ui/noop":
                return
            reason = str(msg.get("reason", "")).strip()
            if not reason or len(reason) > 200:
                return
            _log_client_app_message_received("ui/noop")
            from pipecat.frames.frames import TTSSpeakFrame
            await pusher.push(TTSSpeakFrame(text=reason))

        # The session and handshake must share the exact generation. Using
        # ConsoleSession's default UUID here would make every native request
        # look stale even though the client echoed console/hello correctly.
        console_session = ConsoleSession(
            session_id=runtime.session_id,
            generation=runtime.console_generation,
        )
        shared_content_enabled = (
            command_console_flag_enabled() and
            os.environ.get("JARVIS_SHARED_CONTENT_ENABLED", "false").strip().lower()
            in ("1", "true", "yes")
        )
        async def _analyze_shared_content(
            items: list[Any], question: str, request_id: str, batch_id: str,
        ) -> str:
            """Run content on the exact route disclosed with this approved batch."""
            vision_route = runtime.shared_content_routes.pop(batch_id, None)
            if vision_route is None:
                raise ModelRouteError("the disclosed vision route is unavailable")
            shared_content_service.profile = execution_route_summary(vision_route)["label"]
            return await analyze_shared_content_via_boundary(
                items, question, request_id, resolved_route=vision_route,
                session_id=runtime.session_id,
            )

        shared_content_service = SharedContentService(
            model=_analyze_shared_content if shared_content_enabled else None,
            profile="selected vision route",
        )
        shared_transfer = SharedContentTransferSession(
            shared_content_service, session_id=runtime.session_id,
            generation=runtime.console_generation or None,
            sensitive_turn=runtime.sensitive_turn)

        async def handle_console_result(message: Any) -> None:
            """Resolve a pending voice action acknowledgement from the Mac."""
            msg = _unwrap_client_message(message)
            if (not isinstance(msg, dict) or msg.get("type") != "console/result"
                    or type(msg.get("version")) is not int or msg["version"] != 1):
                return
            request_id = msg.get("request_id")
            if not isinstance(request_id, str):
                return
            try:
                # Foundation encodes UUIDs with uppercase hex; compare UUID
                # identity, not that presentation spelling.
                request_id = str(uuid.UUID(request_id))
                if (uuid.UUID(str(msg.get("session_id"))) != uuid.UUID(runtime.session_id)
                        or uuid.UUID(str(msg.get("generation"))) != uuid.UUID(console_generation)):
                    return
                future = console_waiters.get(request_id)
                if future is None or future.done():
                    return
                # Use the shared protocol ceiling and actual compact UTF-8,
                # not Python's spaced/ASCII-expanded debug spelling. An
                # inventory may contain more native metadata than the voice
                # disclosure needs; reduce only that code through the same
                # bounded disclosure that the tool actually returns.
                encoded = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                weather_key = getattr(future, "_mortimer_weather_subject_key", None)
                if weather_key is not None:
                    if msg.get("code") != "inventory" or not isinstance(msg.get("data"), dict):
                        return
                    candidate = _weather_candidate_inventory(msg["data"], weather_key)
                    if candidate is None:
                        return
                    msg = {**msg, "data": candidate}
                    encoded = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                if len(encoded) > MAX_MESSAGE:
                    expected_action = getattr(future, "_mortimer_console_action", None)
                    if (msg.get("code") != "inventory" or not isinstance(msg.get("data"), dict)
                            or expected_action not in (None, "inventory")):
                        return
                    disclosed = _disclosed_inventory(msg["data"],
                        scope=getattr(future, "_mortimer_inventory_scope", None))
                    if disclosed is None:
                        return
                    msg = {**msg, "data": disclosed[0]}
                    encoded = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    if len(encoded) > MAX_MESSAGE:
                        return
            except (ValueError, TypeError, OverflowError):
                return
            if (not isinstance(msg.get("status"), str)
                    or msg["status"] not in {"ok", "noop", "needs_choice", "pending_user", "unsupported", "error"}):
                return
            choices = msg.get("choices")
            if choices is not None and (not isinstance(choices, list) or any(
                not isinstance(choice, dict)
                or not isinstance(choice.get("id"), str)
                or not isinstance(choice.get("label"), str)
                for choice in choices[:10]
            )):
                return
            future = console_waiters.get(request_id)
            if future is not None and not future.done():
                future.set_result({
                    "status": str(msg.get("status", "error")),
                    "summary": str(msg.get("summary", ""))[:240],
                    "code": str(msg.get("code", "invalid")),
                    "data": msg.get("data") if isinstance(msg.get("data"), dict) else None,
                    "choices": [{"id": choice["id"][:120], "label": choice["label"][:120]}
                                for choice in choices[:10]] if choices is not None else None,
                })

        async def handle_location(message: Any) -> None:
            """Phase 2 D4: location/hello and location/result from the client."""
            if runtime.device_location is not None:
                runtime.device_location.handle_message(_unwrap_client_message(message))

        async def handle_console_ready(message: Any) -> None:
            """Accept readiness only from the hello's session/generation."""
            msg = _unwrap_client_message(message)
            if not isinstance(msg, dict) or msg.get("type") != "console/ready":
                return
            try:
                ready = validate_ready(msg, session_id=runtime.session_id,
                                       generation=console_generation)
            except ValueError:
                _logger.warning("console_ready_rejected")
                return
            if ready:
                console_ready["value"] = True
                _logger.info("console_ready actions=%d input_types=%d",
                             len(ready["actions"]), len(ready["input_types"]))

        async def handle_console(message: Any) -> None:
            """Route versioned console requests through the bounded backend contract."""
            if not command_console_flag_enabled():
                return
            msg = _unwrap_client_message(message)
            if msg is None:
                return
            if msg.get("type") == "console/inventory":
                try:
                    if type(msg.get("version")) is not int or msg["version"] != 1:
                        raise ValueError("unsupported console inventory")
                    if not isinstance(msg.get("data"), dict):
                        raise ValueError("console inventory data must be an object")
                    # Check the complete original envelope before projecting
                    # labels: no unknown field, stale identity or invalid
                    # revision may be hidden by reducing its data object.
                    envelope = validate_inventory({**msg, "data": {}},
                        session_id=runtime.session_id, generation=console_generation)
                    encoded = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    if len(encoded) > MAX_MESSAGE or len(repr(msg)) > MAX_MESSAGE:
                        disclosed = _disclosed_inventory({**msg["data"], "revision": envelope["revision"]})
                        if disclosed is None:
                            raise ValueError("console inventory cannot be disclosed within its size limit")
                        msg = {**msg, "data": disclosed[0]}
                        encoded = json.dumps(msg, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    if len(encoded) > MAX_MESSAGE:
                        raise ValueError("console inventory exceeds size limit")
                    snapshot = validate_inventory(msg, session_id=runtime.session_id,
                                                 generation=console_generation)
                    data = dict(snapshot["data"])
                    data["revision"] = snapshot["revision"]
                    console_session.update_inventory(data)
                    console_inventory_revision["value"] = snapshot["revision"]
                except (ValueError, TypeError, OverflowError) as exc:
                    _log_console_validation_failure("inventory", exc)
                return
            if msg.get("type") != "console/request":
                return
            # Backend owns validation, generation and duplicate handling. The
            # native client remains the state owner for visible selections;
            # until it sends a live inventory we expose only truthful session
            # actions and never invent a target.
            refresh_requests = []
            try:
                def _console_apply(request: dict) -> tuple[str, str]:
                    if request["action"] == "roadmap_control" and request["args"]["operation"] == "refresh":
                        refresh_requests.append(request)
                        return "pending_user", "Reading the local roadmap."
                    if request["action"] == "help":
                        return "ok", "Voice console is ready; choose a visible result or panel action."
                    return "unsupported", "That console action is not wired to this session yet."

                response = console_session.accept(msg, inventory=lambda: {
                    "revision": console_inventory_revision["value"],
                    "panels": [],
                    "results": [],
                    "atlas": {"available": False},
                }, apply=_console_apply)
            except ValueError as exc:
                _log_console_validation_failure("request", exc)
                return
            if refresh_requests:
                try:
                    payload = await _read_console_roadmap(runtime, refresh_requests[0])
                    response.update(status="ok", code="roadmap_snapshot",
                                    summary="Local roadmap snapshot read.", data={"display": payload})
                except Exception:
                    # Never echo tool exceptions, source text or file paths.
                    response.update(status="error", code="roadmap_read_failed",
                                    summary="Roadmap refresh failed; previous snapshot retained.")
                # ConsoleSession caches this same response object: retries
                # replay its settled value and do not launch another read.
            await send_app_message(transport, response)

        async def handle_shared_content(message: Any) -> None:
            """Consume the approved inbound content protocol on the active transport."""
            if not shared_content_enabled:
                return
            msg = _unwrap_client_message(message)
            if not isinstance(msg, dict) or not str(msg.get("type", "")).startswith("input/"):
                return
            if msg.get("type") == "input/analyze":
                result = await shared_transfer.analyze(msg)
                runtime.shared_content_routes.pop(str(msg.get("batch_id", "")), None)
                # Analysis is ephemeral. The answer enters the existing
                # display/result path; bytes and provider responses are not
                # written to the transcript or database here.
                payload = result.get("data") if isinstance(result, dict) else None
                if isinstance(payload, dict) and payload.get("ok"):
                    shared_display = {
                        "surface": "drawer", "kind": "text",
                        "title": "Shared content analysis",
                        "text": str(payload.get("answer", ""))[:12000],
                        "tool": "shared_content",
                    }
                    for item, origin in _compose_display_items(runtime.display_composer, shared_display):
                        await _send_display(transport, item, origin)
            else:
                result = shared_transfer.handle(msg)
                if msg.get("type") == "input/cancel":
                    runtime.shared_content_routes.pop(str(msg.get("batch_id", "")), None)
            await send_app_message(transport, result)

        if webrtc_connection is not None:
            # D-005 update: on the installed pipecat 1.4.0 runner stack the
            # transport-level on_app_message event demonstrably does NOT
            # dispatch to handlers registered as above (the message reaches
            # the pipeline as InputTransportMessageFrame — the runner-added
            # RTVIProcessor logs "Ignoring not RTVI message" — but the
            # transport event never fires our handler). The connection-level
            # "app-message" event is the same event the transport itself
            # subscribes to; registering there is the working receive path
            # for both the locked raw shape and the client-js envelope.
            #
            # MORTIMER_AGENT_TRUST_PLAN.md D19: the dead transport-level
            # on_app_message handler (registered via @transport's own
            # event_handler decorator) that used to sit above this comment
            # never fired, per the D-005 note above, and has been removed.
            # Its removal was gated on the plan's exact precondition —
            # grepping this file for the connection-level registration
            # immediately below and confirming it was the ONLY match —
            # before deleting anything.
            @webrtc_connection.event_handler("app-message")
            async def on_connection_app_message(connection: Any, message: Any) -> None:
                await handle_voice_set(message)
                await handle_ui_noop(message)
                await handle_console_result(message)
                await handle_console_ready(message)
                await handle_console(message)
                await handle_shared_content(message)
                await handle_location(message)
                await handle_turn_typed(message)
                await handle_approval_decide(message)
        elif client_messages is not None:
            # WebSocket transport (native-audio plan §3.2 findings): no
            # connection object and no on_app_message event — the same two
            # handlers run from the pipeline processor instead.
            client_messages.bind(handle_voice_set, handle_ui_noop,
                                  handle_console_result, handle_console_ready,
                                  handle_console, handle_shared_content,
                                  handle_location, handle_turn_typed,
                                  handle_approval_decide)

        if getattr(runtime, "decision_prestart", None) is not None:
            runtime.decision_prestart.start()  # Stopped in the finally below.
        runner = PipelineRunner()
        try:
            await runner.run(task)
        finally:
            # T3.2: first, before anything below can await — a late result
            # landing from here on goes to the notice outbox. (Also set at
            # the top of on_client_disconnected; this covers every other end.)
            runtime.alive = False
            if runtime.local_hearing is not None:
                await runtime.local_hearing.close()
            notices.clear_live_session(runtime.session_id)
            if runtime.approvals is not None:
                runtime.approvals.close()
            for typed_task in list(typed_tasks):
                typed_task.cancel()
            shared_transfer.close()
            await watcher.stop()
            await memory_watcher.stop()
            if runtime.keyhealth_notice is not None:
                await runtime.keyhealth_notice.stop()
            if plan_watcher is not None:
                await plan_watcher.stop()
            if research_watcher is not None:
                await research_watcher.stop()
            if progress_watcher is not None:
                await progress_watcher.stop()
            runtime.timing.clear()
            if follow_ups is not None:
                await follow_ups.stop()
            # U2.5: fold this session into long-term memory. Best-effort,
            # hard-capped — memory work must never delay shutdown.
            #
            # Reliable-memory plan D1: the only failure this outer except can
            # actually catch is asyncio.TimeoutError from the wait_for below
            # (update_memory_from_session already catches and logs every
            # internal failure itself). Previously that specific case was
            # swallowed with zero log line, making it impossible to tell from
            # the logs whether a session's memory fold-in happened, timed
            # out, or errored.
            try:
                await asyncio.wait_for(
                    update_memory_from_session(
                        settings, runtime.session_id,
                        # Phase 2 kill switch (MORTIMER_OPTIMIZATION_PLAN.md):
                        # see jarvis/bot/memory_watcher.py's tick_once for
                        # why this is computed the same way at both call
                        # sites instead of defaulting inside the function.
                        extract_facts_and_observations=not memory_extraction_v2_enabled(),
                    ),
                    timeout=MEMORY_EXTRACTION_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                _logger.warning(
                    "memory_extraction_timeout session=%s", runtime.session_id
                )
            except Exception as exc:  # noqa: BLE001 — memory must never break shutdown
                _log_best_effort_failure(
                    "memory_extraction_failed", exc, session_id=runtime.session_id,
                )

            # Durable admission stages must observe the final transcript pair
            # even when the standalone global cursor has not polled it yet.
            # This inserts only idempotent source IDs and never moves the
            # global cursor; model work runs off the voice loop.
            if (getattr(settings, "jarvis_memory_automation_enabled", False)
                    and os.environ.get("JARVIS_MEMORY_AUTOMATION_ENABLED", "false").lower()
                    in {"1", "true", "yes"}):
                try:
                    result = await asyncio.to_thread(
                        process_session_admission, settings, runtime.session_id,
                    )
                    _logger.info(
                        "memory_admission_teardown staged=%d claimed=%d extracted=%d "
                        "classified=%d applied=%d failed=%d session=%s",
                        result["staged"], result["claimed"], result["extracted"],
                        result["classified"], result["applied"], result["failed"],
                        runtime.session_id,
                    )
                except Exception as exc:  # noqa: BLE001 — admission must not delay shutdown
                    _log_best_effort_failure(
                        "memory_admission_teardown_failed", exc,
                        session_id=runtime.session_id,
                    )

            # B4/B6: extraction can enqueue a final classification job after
            # the last periodic sweep. Drain one bounded batch now so the
            # session does not leave explicit metadata waiting for a future
            # connection. This is best-effort and runs only during teardown;
            # it cannot block an active voice turn or alter stored content.
            if (getattr(settings, "jarvis_memory_automation_enabled", False)
                    and memory_automation_enabled()):
                try:
                    result = await asyncio.to_thread(
                        process_automation_jobs, settings,
                        ConfiguredMemoryClassifier(settings),
                    )
                    _logger.info(
                        "memory_automation_teardown claimed=%d applied=%d failed=%d session=%s",
                        result["claimed"], result["applied"], result["failed"], runtime.session_id,
                    )
                except Exception as exc:  # noqa: BLE001 — automation must never break shutdown
                    _log_best_effort_failure(
                        "memory_automation_teardown_failed", exc,
                        session_id=runtime.session_id,
                    )

            # W1 (2026-08-31): knowledge-base digest, separate layer from
            # the facts fold-in above. Same never-break-shutdown discipline;
            # write_session_digest already catches and logs every internal
            # failure itself (mirrors update_memory_from_session's own
            # contract), so this wrapper only needs to guard the await.
            try:
                await asyncio.wait_for(
                    write_session_digest(settings, runtime.session_id),
                    timeout=MEMORY_EXTRACTION_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                _logger.warning(
                    "kb_digest_timeout session=%s", runtime.session_id
                )
            except Exception as exc:  # noqa: BLE001 — digest must never break shutdown
                _log_best_effort_failure(
                    "kb_digest_failed", exc, session_id=runtime.session_id,
                )
            # MORTIMER_SESSION_MISSES_PLAN.md S3 — Deepgram Flux streams for
            # the whole connection and emits no usage metric; bill the
            # session's wall-clock as streamed audio. Never raises
            # (record_call catches internally); never delays shutdown.
            try:
                if runtime.local_hearing is None and runtime.cloud_hearing:
                    record_call(
                        rung="stt",
                        provider="deepgram",
                        model="flux-general-en",
                        session_id=runtime.session_id,
                        quantity=max(0.0, time.monotonic() - session_started),
                        unit="seconds",
                    )
            except Exception as exc:  # noqa: BLE001
                _log_best_effort_failure(
                    "stt_ledger_row_failed", exc, session_id=runtime.session_id,
                )
    finally:
        # Session-owned brief jobs: the teardown path when no disconnect
        # callback fires (WebRTC, crashes). Before registry.stop().
        brief_jobs = getattr(runtime, "brief_jobs", None)
        if brief_jobs is not None:
            try:
                await brief_jobs.aclose()
            except Exception as exc:  # noqa: BLE001
                _logger.warning("brief_jobs_close_failed type=%s", type(exc).__name__)
        decision_prestart = getattr(runtime, "decision_prestart", None)
        if decision_prestart is not None:
            try:
                await decision_prestart.aclose()
            except Exception as exc:  # noqa: BLE001
                _logger.warning("decision_prestart_close_failed type=%s", type(exc).__name__)
        if getattr(runtime, "skill_creator_dispatch_registered", False):
            from jarvis.bot.skill_creator_dispatch import unregister_session

            unregister_session(runtime.session_id)
        # Item 11: a delegation the user walked away from is still doing its
        # work, and its tools live in this registry. Wait for it, bounded,
        # before pulling the registry out from under it -- measured
        # 2026-09-16, a developer run lost its last two tool calls to
        # "Available: none" eight seconds after the client disconnected.
        still = await drain_detached(runtime.detached_runs,
                                     timeout=DETACHED_DRAIN_TIMEOUT_S)
        if still:
            _logger.warning(
                "session_teardown_under_detached_runs session=%s runs=%d",
                runtime.session_id, still,
            )
        if skill_runtime_task is not None:
            skill_runtime_task.cancel()
            try:
                await skill_runtime_task
            except asyncio.CancelledError:
                pass
        # T3.1: shared registries outlive the session. Stop only a registry
        # owned by this connection, after detached work has drained.
        if not registry_is_shared:
            await registry.stop()
