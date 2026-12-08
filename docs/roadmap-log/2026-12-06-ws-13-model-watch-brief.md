---
date: 2026-12-06
system: codex
rows: [WS-13]
prs: [461]
---

# WS-13 — Model Watch in the unified Daily Brief

## Request and bounded scope

Larry: "Add this to Mortimer daily briefing" (2026-12-06, America/New_York),
referring to the Mortimer Model Watch for voice latency, routing accuracy and
local deployment improvements. System/model: Codex / Astra. Session: Mortimer
Model Watch setup and Daily Brief follow-up; no public share URL supplied.

This is a documentation/design claim into main on
`codex/ws13-model-watch-brief-20261206`. WS-13 remains the one brief assembler.
Codex owns only this amendment; Claude retains runtime ownership and WS-41's
model-source paths. Runtime integration requires its own exact claim before
code under AGENTS.md and ROADMAP §0.

## Changes

- Add §R.0g.1 to the existing mail/calendar/brief plan: a concise Model Watch
  section after Bitcoin and before Problems, omitted when there is no new
  qualifying finding.
- Require verified comparisons, source/evidence dates, honest unknowns,
  local feasibility and proposed sandbox tests; distinguish published results
  from executed Mortimer measurements.
- Define public-source/private-assembly isolation, report identity/freshness/
  deduplication and no execution side effects. Preserve the confidential
  card's no-URL/no-share/no-export requirements.
- Record that the current mail-only tool has no verified import from the
  ChatGPT watch. The approximately 08:00 Eastern watch and 06:30 local status
  job do not establish the combined brief's schedule or same-morning delivery.
- Register only this bounded docs claim in WS-13 Owner/Where/Scope.
- The existing ChatGPT watch was updated and its successful save confirmed
  to emit a briefing-ready section. Native import, display and speech remain
  unverified; no claim of live Mortimer delivery is made.

No new plan, row, shared identifier, configuration key, route, port, migration
or launchd label is introduced. No other row, status line, progress entry or
acceptance checkbox is changed. No model download, installation, inference,
benchmark execution, certification/proposal, live settings, merge or deployment.

## Source and overlap evidence

- Base main: `19f1e6da994424913e2f853225db5e415cd10a9e`.
- Inspected next: `e3317a0100b7c6efd3e1bd3e557f5f318a7cc589`.
- Programme consolidation #460 is merged; ROADMAP §5.1 makes WS-13 the one
  modular Daily Brief assembler and WS-41 the model-notice source.
- `jarvis/bot/brief_tool.py` / `jarvis/brief.py` expose the current mail-only
  brief; `jarvis/model_sync/run.py` and the existing status APIs do not provide
  an external ChatGPT report importer.
- The only open PR at inspection, #458, includes the plan's already-merged
  #457 Bitcoin morning-price amendment. This PR starts from current main and
  preserves that paragraph byte-for-byte; no WS-44 code is touched.

## Validation

- Existing `scripts/check_roadmap.py` on the exact-main validation snapshot:
  0 errors, 1 warning, exit 0. Complete front matter from all 321 main
  top-level roadmap logs was checked. The warning is the absent Git ancestry:
  branch checks are skipped. No Mac receipts or live delivery were checked.
- The same checker on the proposed snapshot, including this new log:
  0 errors, 1 warning, exit 0; the same missing-ancestry warning and no new
  findings. This validates roadmap structure and all 322 log headers, not Git
  branch ancestry, Mac receipts or runtime behavior.
- Full-text comparison verifies ROADMAP changes only WS-13 Owner/Where/Scope;
  all status/remaining-work/next-step/updated lines and all checkboxes match.
- Reverse comparison verifies the plan changes only the R.0g.1 insertion and
  its superseded "not decided" sentence; original content is preserved.
- `git diff --no-index --check` reports no whitespace diagnostics
  (exit 1 reflects the differing snapshots).
- No runtime tests are warranted for this documentation-only change.

## Remaining work and next actor

- Larry: merge this reviewable design/claim PR at his discretion.
- WS-13/WS-41 implementers: identify the actual authorized public-report
  transport, precise local validation/deduplication and payload paths, and
  register the implementation claim before code. Preserve the single assembler.
- Implementer, then Larry: verify import and native rendering/speech with
  separate receipts on an eligible build. Until then, the watch's brief-ready
  output is available in ChatGPT; Mortimer delivery remains unimplemented.
- Claude's daily batch: fold only merged, evidenced status from this log.
