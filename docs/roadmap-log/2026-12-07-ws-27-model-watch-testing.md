---
date: 2026-12-07
system: codex
rows: [WS-27, WS-13]
prs: [461]
---

# Model Watch sandbox testing in the roadmap

## Request, scope and changes

Larry: "Add this testing to Mortimer roadmap" (2026-12-07).
System/model: Codex / Astra. Session: Mortimer Model Watch and Daily Brief
follow-up; no public share URL supplied.

Extend the existing documentation PR #461 on
`codex/ws13-model-watch-brief-20261206`, based on main
`19f1e6da994424913e2f853225db5e415cd10a9e` and its prior head `a1e8f03`:

- Register the bounded test-planning amendment in WS-27 Where/Scope and add
  planned coverage under that existing roadmap row.
- Add §3.2.1 to the canonical enhancement plan, reusing P1/P2/P5 and the
  existing voice evaluation protocol and local-model runbook.
- Cover repeatable baselines; paired voice latency/interaction; per-task
  routing scores; combined local resource/load/three-day observation;
  synthetic privacy/failure proof; existing voice-quality comparisons; and
  honest evidence handoff to the Daily Brief.
- Add a WS-13 cross-reference: it consumes evidence and does not run a second
  model comparison. WS-41 remains the source/discovery dependency;
  WS-43/44, WS-42/05 and their runtime ownership remain intact.
- Apply the December 6 local-only/hardware-neutral/current-voice policy over
  historical October defaults. Keep proposed thresholds/counts distinct
  from approved gates and allow retain-incumbent/inconclusive outcomes.

This is a design/roadmap addition only. It creates no new plan or workstream,
runtime claim, schedule, shared identifier, installation, benchmark execution,
pipeline change, merge, deployment or acceptance result.

## Validation and overlap

Current main is unchanged since the prior #461 preparation. Its stored
ROADMAP/checker bytes match their Git blob hashes; the baseline checker still
reports 0 errors, 1 warning (Git ancestry absent; branch checks skipped).

Executed amendment validation: the unchanged roadmap checker reports 0 errors,
1 warning, exit 0 across all 323 log headers; the same missing-ancestry warning
as baseline. Full-text reverse comparison confirms the roadmap delta is only
WS-27 Where/Scope plus its planned coverage, and that the enhancement insertion
and brief cross-reference preserve every original byte outside those changes.
All status/remaining-work/next-step/updated fields, checkboxes, prior #461
content and both plans' Bitcoin sections are unchanged. The whitespace check
has no diagnostics. No runtime or Mac validation was run. #458's plan diffs
are inherited Bitcoin design changes from main and are preserved.

## Remaining work and next actor

- Larry: merge #461 at his discretion to land the planned coverage.
- A later scoped implementer: reconcile current claims, actual Mac/runtime
  identity, existing isolation and approved run resources; then execute the
  applicable P1/P2/P5 tests and retain matched evidence.
- WS-13 implementer: verify actual import/display/speech receipts separately.
- Claude's daily status batch: record only merged work and actual evidence.
