"""Private evidence capture for one model attempt (WS-05).

One instance watches one ``execute_chat`` call. It turns each request, event
and result into the bounded metadata ``jarvis.execution_attribution`` accepts
and lets the object go: no text, arguments, tool output, policy source,
exception or provider extra is kept. The owner supplies the attempt identity
and the inventory; neither is ever worked out from order or timing.

    capture = AttemptCapture(request, catalog, attempt_id=...)
    try:
        result = await execute_chat(request, resolved, event_sink=capture.sink(sink), ...)
    except BaseException as exc:
        report = capture.finish(error=exc)
        raise
    report = capture.finish(result=result)

Nothing here raises into the call it watches. A capture that cannot be bound
stays inert and says so. A streamed request still needs the owner's own
``event_sink_policy``; the executor checks it exactly as before.

Nothing in Mortimer uses this yet. Connecting a live caller or storing a
report needs its own claim.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jarvis.execution_attribution import (
    _LEVELS, _REASONS, _UUID, Attribution, Catalog, Evidence, _Attempt, _label, _require,
    _validate_pair,
)
from jarvis.model_execution import (
    ModelExecutionEvent, ModelExecutionRequest, ModelExecutionResult,
)
from jarvis.privacy_policy import DataPolicy

# Text deltas are counted, not kept, so these bound a call of any length.
MAX_EVENTS = 256
MAX_OUT_OF_ORDER = 64


@dataclass(frozen=True)
class Capture:
    """One sealed attempt. ``complete`` is true only when ``gaps`` is empty.

    Gaps: ``unbound`` (never bound, nothing accepted), ``foreign`` (another
    attempt's record was refused), ``invalid`` (a record outside the inventory
    or format), ``conflict`` (the evidence contradicts itself, so there is no
    attribution), ``missing`` (a sequence number or the closing event),
    ``overflow`` (a bound was reached), ``no_events`` and ``no_outcome``.

    ``attribution.result_model`` is the model the resolver selected. It is not
    the provider's own statement of what ran.
    """

    attribution: Attribution | None
    gaps: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not self.gaps


class AttemptCapture:
    """Use one instance per attempt; a retry needs its own."""

    def __init__(self, request: ModelExecutionRequest, catalog: Catalog, *, attempt_id: str,
                 requested_profile: str | None = None, selected_route: str | None = None):
        self._gaps: set[str] = set()
        self._report: Capture | None = None
        self._key: tuple[str, str, str] | None = None
        self._catalog = catalog
        self._attempt = _Attempt()
        self._next = 1                  # Every sequence number below this was seen.
        self._ahead: set[int] = set()   # Seen beyond a hole.
        try:
            _require(type(request) is ModelExecutionRequest and type(catalog) is Catalog)
            _require(type(attempt_id) is str and re.fullmatch(_UUID, attempt_id) is not None)
            _validate_pair(request.parent_request_id, request.task_id)
            self._attempt.add(Evidence(attempt_id, request, requested_profile, selected_route), catalog)
            # A call refused before its first event reports no effective
            # policy, so take it from the content the request carries. The
            # executor gives plain-text context the default policy; so does this.
            for item in (*request.context, *request.attachments):
                policy = DataPolicy() if type(item) is str else item.data_policy
                _require(type(policy) is DataPolicy)
                self._attempt.privacy = max(self._attempt.privacy, _LEVELS[policy.level])
            self._key = (request.parent_request_id, request.task_id, attempt_id)
        except Exception:  # noqa: BLE001 — an unbound capture must not stop the call
            self._gaps.add("unbound")

    def sink(self, forward: Callable[[ModelExecutionEvent], Any] | None = None,
             ) -> Callable[[ModelExecutionEvent], Any]:
        """An event sink that records metadata, then behaves exactly as ``forward``."""
        def observe(event: ModelExecutionEvent) -> Any:
            self.observe(event)
            return None if forward is None else forward(event)
        return observe

    def observe(self, event: ModelExecutionEvent) -> bool:
        """Record one event. False when it was not accepted. Never raises."""
        if self._report is not None or self._key is None:
            return False
        try:
            return self._observe(event)
        except Exception:  # noqa: BLE001 — capture never owns the call's outcome
            self._gaps.add("invalid")
            return False

    def _observe(self, event: ModelExecutionEvent) -> bool:
        _require(type(event) is ModelExecutionEvent)
        _require(type(event.sequence) is int and event.sequence > 0)
        if (event.parent_request_id, event.task_id) != self._key[:2]:
            self._gaps.add("foreign")
            return False
        sequence, events = event.sequence, self._attempt.events
        text = event.event_type == "text_delta"
        repeated = sequence < self._next or sequence in self._ahead
        # Text is not kept, so a repeat may only be text where nothing is kept
        # (or where a bound already dropped the first copy).
        if repeated and text != (sequence not in events) and "overflow" not in self._gaps:
            self._gaps.add("conflict")
            return False
        if repeated and "overflow" in self._gaps and sequence not in events:
            return False
        try:
            self._attempt.add(Evidence(self._key[2], event), self._catalog)
        except ValueError:
            self._gaps.add("conflict" if repeated else "invalid")
            return False
        if text:
            del events[sequence]
        if repeated:
            return True
        # Closing events are the outcome, so the bound leaves room for them.
        closing = event.event_type in {"completed", "failed", "cancelled"}
        if len(events) > MAX_EVENTS + (2 if closing else 0):
            self._gaps.add("overflow")
            del events[sequence]
        if sequence == self._next:
            self._next += 1
            while self._next in self._ahead:
                self._ahead.remove(self._next)
                self._next += 1
        elif len(self._ahead) < MAX_OUT_OF_ORDER:
            self._ahead.add(sequence)
        else:
            self._gaps.add("overflow")
        return True

    def finish(self, *, result: ModelExecutionResult | None = None,
               error: BaseException | None = None, refused: str | None = None) -> Capture:
        """Seal the attempt with what the call did. Later calls return the same report.

        ``refused`` is the owner's own statement that its guard stopped the
        call before dispatch. It is never guessed from ``error``: one exception
        type covers privacy, capability and availability refusals.
        """
        if self._report is None:
            attribution = None
            if self._key is not None:
                try:
                    attribution = self._finish(result, error, refused)
                except Exception:  # noqa: BLE001 — a contradiction has no attribution
                    self._gaps.add("conflict")
            if "conflict" in self._gaps:
                attribution = None
            self._report = Capture(attribution, tuple(sorted(self._gaps)))
            self._attempt = _Attempt()
            self._ahead = set()
        return self._report

    def _finish(self, result: Any, error: BaseException | None, refused: str | None) -> Attribution:
        attempt, gaps = self._attempt, self._gaps
        _require(result is None or (error is None and refused is None))
        if result is not None:
            if type(result) is not ModelExecutionResult:
                gaps.add("invalid")
            elif (result.parent_request_id, result.task_id) != self._key[:2]:
                gaps.add("foreign")
            else:
                try:
                    attempt.add(Evidence(self._key[2], result), self._catalog)
                except ValueError:
                    gaps.add("invalid")
        elif refused is not None:
            workload, profile, route, _, level = attempt.request
            attempt.request = (workload, profile, route, _label(refused, _REASONS), level)
        elif error is None:
            gaps.add("no_outcome")

        kinds = {sequence: attempt.events[sequence][0] for sequence in sorted(attempt.events)}
        closing = [kind for kind in kinds.values() if kind in {"completed", "failed", "cancelled"}]
        if self._ahead:
            gaps.add("missing")
        if self._next == 1 and not self._ahead:
            if refused is None:
                gaps.add("no_events")
        elif result is not None:
            if "completed" not in closing:
                gaps.add("missing")
        elif error is not None:
            expected = "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            _require(closing[-1:] in ([], ["completed"], [expected]))
            if closing[-1:] != [expected]:
                gaps.add("missing")
        # The executor reports "completed" before its last cancellation check,
        # so without an accepted result that event proves no delivery, and a
        # failure or cancellation after it is the real outcome.
        if attempt.result is None and closing[:1] == ["completed"] and "completed" not in closing[1:]:
            first = next(sequence for sequence, kind in kinds.items() if kind == "completed")
            _require(all(kind in {"failed", "cancelled"} for sequence, kind in kinds.items()
                         if sequence > first))
            del attempt.events[first]
        return attempt.finish(self._key)
