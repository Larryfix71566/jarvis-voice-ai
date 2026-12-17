"""Offline, payload-free attribution of model execution evidence.

The execution owner binds each record to its attempt at capture time. Existing
events/results lack attempt IDs. Never reconstruct that binding from ordering,
timestamps or current configuration. A result reports the resolver's model,
not independent provider attestation. This projection grants no access rights.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import NamedTuple, get_args

from jarvis.model_execution import (
    ExecutionEventType,
    ModelExecutionEvent,
    ModelExecutionRequest,
    ModelExecutionResult,
    ModelToolCall,
)
from jarvis.model_routing import ROUTES
from jarvis.privacy_policy import DataPolicy, PrivacyLevel


@dataclass(frozen=True)
class Catalog:
    """Trusted, caller-supplied inventory. Never derive it from the evidence."""

    workloads: frozenset[str]
    profiles: frozenset[str]
    # Permitted (model, provider, route, billing) identities in this inventory.
    identities: frozenset[tuple[str, str, str, str]]
    tools: frozenset[str]


@dataclass(frozen=True, repr=False)
class Evidence:
    """One owner's observation. Omit payloads from the wrapper's repr."""

    attempt_id: str | None
    record: ModelExecutionRequest | ModelExecutionEvent | ModelExecutionResult
    # Owner metadata belongs only on the request. Refusal requires positive
    # evidence from the pre-dispatch guard, not just a missing response.
    requested_profile: str | None = None
    selected_route: str | None = None
    refused_before_dispatch: str | None = None


@dataclass(frozen=True)
class Attribution:
    parent_request_id: str
    task_id: str
    attempt_id: str | None
    workload: str | None
    requested_profile: str | None
    selected_route: str | None
    privacy: str
    outcome: str
    reason: str | None
    evidence: tuple[str, ...]
    # A result supplied in context may come from a previous model turn.
    # Name sets do not prove individual tool calls succeeded.
    requested_tools: tuple[str, ...]
    supplied_tool_results: tuple[str, ...]
    result_model: str | None = None
    provider: str | None = None
    result_route: str | None = None
    billing: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    duration_ms: float | None = None


# Deliberately support only opaque UUIDs and bounded existing task forms.
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_MEMORY = r"(?:(?:memory-extraction|memory-replay):[0-9a-f]{24}|memory-fold:[0-9a-f]{32})"


def _validate_pair(parent: str, task: str) -> None:
    _require(type(parent) is str and type(task) is str)
    if re.fullmatch(_MEMORY, parent):
        _require(task == parent)
        return
    _require(re.fullmatch(_UUID, parent) is not None)
    if re.fullmatch(_UUID, task) or task == f"kb-digest:{parent}":
        return
    _require(re.fullmatch(rf"subagent:{parent}:" + r"[0-9]{1,6}", task) is not None)


_LEVELS = {level.name.lower(): level for level in PrivacyLevel}
_TERMINAL = {"completed", "failed", "cancelled"}
_REASONS = {"privacy", "capability", "budget", "unavailable"}
_ERRORS = {"timeout", "ModelRouteError", "ModelExecutionInputError", "ModelExecutionOutputError"}


def _require(valid: bool) -> None:
    if not valid:
        raise ValueError("Invalid or conflicting execution evidence")


def _label(value: str, allowed: Iterable[str]) -> str:
    _require(type(value) is str and value in allowed)
    return value


def _count(value: int | None) -> int | None:
    _require(value is None or (type(value) is int and 0 <= value < 2**63))
    return value


class _Result(NamedTuple):
    model: str
    provider: str
    route: str
    billing: str
    prompt_tokens: int | None
    completion_tokens: int | None
    duration_ms: float
    tool_names: tuple[str, ...]
    level: PrivacyLevel


@dataclass
class _Attempt:
    privacy: PrivacyLevel = PrivacyLevel.APPROVED_EXTERNAL
    request: tuple | None = None
    events: dict[int, tuple] = field(default_factory=dict)
    result: _Result | None = None
    requested_tools: set[str] = field(default_factory=set)
    supplied_tool_results: set[str] = field(default_factory=set)

    def add(self, item: Evidence, catalog: Catalog) -> None:
        record = item.record
        _require(type(record.data_policy) is DataPolicy)
        level = _LEVELS[_label(record.data_policy.level, _LEVELS)]
        self.privacy = max(self.privacy, level)
        if type(record) is ModelExecutionRequest:
            profile, route, refusal = (
                item.requested_profile,
                item.selected_route,
                item.refused_before_dispatch,
            )
            if profile is not None:
                _label(profile, catalog.profiles)
            if route is not None:
                _label(route, ROUTES)
            if refusal is not None:
                _label(refusal, _REASONS)
            request = (_label(record.workload, catalog.workloads), profile, route, refusal, level)
            _require(self.request is None or self.request == request)
            self.request = request
            return

        _require(
            all(
                x is None
                for x in (item.requested_profile, item.selected_route, item.refused_before_dispatch)
            )
        )
        if type(record) is ModelExecutionEvent:
            _require(type(record.sequence) is int and 0 < record.sequence < 2**63)
            kind = _label(record.event_type, get_args(ExecutionEventType))
            stage = record.progress_stage
            if kind == "progress":
                _label(stage, {"provider_request", "response_received"})
            else:
                _require(stage is None)
            tool = None
            if kind in {"tool_request", "tool_result"}:
                tool = _label(record.tool_name, catalog.tools)
                if kind == "tool_request":
                    self.requested_tools.add(tool)
                else:
                    self.supplied_tool_results.add(tool)
            error = None
            if record.error_code is not None:
                _require(kind == "failed" and type(record.error_code) is str)
                error = record.error_code if record.error_code in _ERRORS else "other"
            event = (kind, stage, error, tool, level)
            _require(self.events.setdefault(record.sequence, event) == event)
            return

        identity = (record.model, record.provider, record.route, record.billing)
        _require(all(type(v) is str for v in identity) and identity in catalog.identities)
        _label(record.route, ROUTES)
        ms = record.duration_ms
        _require(type(ms) in (int, float) and 0 <= ms < 2**63 and math.isfinite(ms))
        _require(
            type(record.tool_calls) is tuple
            and all(type(c) is ModelToolCall for c in record.tool_calls)
        )
        names = tuple(_label(call.name, catalog.tools) for call in record.tool_calls)
        result = _Result(
            *identity,
            _count(record.prompt_tokens),
            _count(record.completion_tokens),
            ms,
            names,
            level,
        )
        _require(self.result is None or self.result == result)
        self.result = result
        self.requested_tools.update(names)

    def finish(self, key: tuple) -> Attribution:
        workload, profile, route, refusal, _ = self.request or (None,) * 5
        sources = ["request"] if self.request else []
        outcome, reason = "incomplete", None
        for seq in sorted(self.events):
            kind, stage, error, _, _ = self.events[seq]
            _require(outcome == "incomplete")
            if kind in _TERMINAL:
                outcome, reason = kind, error
            if stage and stage not in sources:
                sources.append(stage)
        if self.events:
            sources.append("events")
        if refusal:
            _require(self.result is None and not self.events)
            outcome, reason = "refused", refusal
            sources.append("guard")
        if self.result:
            _require(outcome in {"incomplete", "completed"})
            _require(route is None or route == self.result.route)
            outcome = "completed"
            sources.append("result")
        return Attribution(
            *key,
            workload,
            profile,
            route,
            self.privacy.name.lower(),
            outcome,
            reason,
            tuple(sources),
            tuple(sorted(self.requested_tools)),
            tuple(sorted(self.supplied_tool_results)),
            result_model=self.result.model if self.result else None,
            provider=self.result.provider if self.result else None,
            result_route=self.result.route if self.result else None,
            billing=self.result.billing if self.result else None,
            prompt_tokens=self.result.prompt_tokens if self.result else None,
            completion_tokens=self.result.completion_tokens if self.result else None,
            duration_ms=self.result.duration_ms if self.result else None,
        )


def project(records: Iterable[Evidence], catalog: Catalog) -> tuple[Attribution, ...]:
    """Group by validated identity, in first-seen order. No inferred joins.

    An unbound historical observation can stand alone. Multiple observations
    for that task require explicit attempt IDs or the join is ambiguous.
    """
    groups: dict[tuple, _Attempt] = {}
    owners: dict[str, tuple[str, str]] = {}
    bound: dict[tuple[str, str], bool] = {}
    for item in records:
        _require(type(item) is Evidence)
        record = item.record
        _require(type(record) in (ModelExecutionRequest, ModelExecutionEvent, ModelExecutionResult))
        parent, task, attempt = record.parent_request_id, record.task_id, item.attempt_id
        _validate_pair(parent, task)
        pair = (parent, task)
        if attempt is not None:
            _require(type(attempt) is str and re.fullmatch(_UUID, attempt) is not None)
            _require(owners.setdefault(attempt, pair) == pair)
        _require(pair not in bound or (bound[pair] and attempt is not None))
        bound[pair] = attempt is not None
        key = (parent, task, attempt)
        groups.setdefault(key, _Attempt()).add(item, catalog)
    return tuple(group.finish(key) for key, group in groups.items())
