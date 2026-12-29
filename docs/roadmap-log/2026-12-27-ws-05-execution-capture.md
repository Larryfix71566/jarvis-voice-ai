---
date: 2026-12-27
system: claude
rows: [WS-05]
prs: []
---
# WS-05: per-attempt evidence capture for the model executor

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. Claim: #542 on `main`, assigned to Codex and not built; its prerequisite #540 is on `next`. Larry, in this session, authorized Claude to take roadmap work mapped to Codex.

## What changed

New `jarvis/execution_capture.py`. One `AttemptCapture` watches one `execute_chat` call and produces one sealed report: #540's attribution plus a list of what is missing or wrong. Nothing in Mortimer uses it. `jarvis/model_execution.py` and `jarvis/execution_attribution.py` are unchanged.

- The caller supplies the attempt ID and the inventory. A retry needs its own instance. No retry or parent is worked out from timing.
- Text, arguments, tool output, policy source, exceptions and provider extras are not kept, even during the call. Text events are counted only. At most 256 other events and 64 out-of-order numbers are kept.
- Lost events, overflow, another attempt's records and contradictions are reported as gaps. A contradiction gives no attribution at all.
- The executor sends `completed` before its last cancellation check. A `completed` event without a returned result is therefore reported as incomplete, and a cancellation after it as cancelled.
- Privacy is the strictest level seen, including the request's context and attachments, so a call refused before its first event is labelled correctly.
- Capture never raises into the call. An instance that cannot be bound accepts nothing and reports `unbound`.

## For whoever connects it

- A refusal reason is recorded only when the caller states it. `ModelRouteError` covers privacy, capability and availability refusals alike, so the exception does not say which. A clear reason would need a change in `jarvis/model_execution.py`, outside this claim.
- A streamed request still needs the caller's own `event_sink_policy`. Adding capture to a streamed call that has no sink today would make the executor refuse it.
- `result_model` is the model the resolver selected, not the provider's statement of what ran.

## Evidence

Linux, Python 3.12, locked dependencies. No network, account, live data or stored record.

- `tests/unit/test_execution_capture.py`: 55 cases. The call paths run the real executor with in-process fake clients: tools, streaming, two interleaved attempts and a failed one checked against a separate list, timeout, cancellation during and after the call, and refusal before any event.
- 18 deliberate breaks of the module each fail at least one case.
- The full suite was run on this branch before these cases were added: 11,037 passed, 137 skipped, 0 failed, one teardown error that occurs only when the tests run as root. These cases and `test_execution_attribution.py` were run on their own after it and pass.
- `ruff check --isolated --select F` on both files: clean.

## Next actor

larry: merge into `next`. Connecting a live caller or writing ledger records needs a separate claim.
