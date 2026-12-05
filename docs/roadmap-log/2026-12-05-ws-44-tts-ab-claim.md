---
date: 2026-12-05
system: codex
rows: [WS-44]
prs: [459]
---

# WS-44: claim the blind listening comparison

System: Codex (Astra). Session: Larry's December 5 Mortimer development
continuation, with sub-agents requested. No session share URL is available.

Closure plan §10.9 package 4 already dispatches the blind listening script
to Codex. This documentation-only claim names
`codex/ws44-tts-ab-claim-20261205` into `main` and the future implementation
branch `codex/ws44-tts-ab-20261205` into `next`. Implementation starts after
Larry merges the claim and current `main` is reconciled, as the existing
package protocol requires.

The existing package scope is `scripts/tts_ab.py`,
`tests/unit/test_tts_ab.py`, and its own roadmap log. It compares two or more
named sources: folders of prepared WAV files, a voice on the local speech
service, or explicitly selected ElevenLabs through the existing TTS factory.
Samples receive shuffled names with a separate answer key; reveal waits for
`scores.csv` and reports scores and head-to-head results. Optional folder
metrics are premeasured inputs, displayed alongside the scores without
claiming new timing or memory measurements.

Only WS-44's `Where` branch registration changes. Ownership, other scopes,
status fields, plans and acceptance checkboxes are unchanged. No new shared
keys, ports, labels or other reservations are needed. There are no source
changes, model runs or installations, voice selections, or changes to the
live pipeline or its configuration. No implementation, listening results,
latency result or acceptance is claimed.

Validation against `origin/main` `1bb52eb`: `python scripts/check_roadmap.py`
reports 0 errors and 0 warnings; `git diff --check` passes. No runtime tests
were needed or run for this branch registration.

Next actor: Larry merges this claim; Codex then builds and tests package 4
in its named implementation branch. Larry's blind listening check remains
separate from offline script validation.
