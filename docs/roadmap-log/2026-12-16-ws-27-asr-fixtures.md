---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: [522]
---
# WS-27 · offline speech recognition fixtures

Larry authorized this draft in parallel with the scope claim in #519. Merge that claim on `main` before this change on `next`.

Added 20 synthetic development prompts with expected outcomes, checks for separate development, screening and final inventories, and a deterministic paired trial schedule. The planner checks the explicit cap and the seven final categories. It accepts up to six variant digests for planning only. The sixth remains a proposal under #511.

## Verification

35 tests passed, including synthetic inventory separation, repeated pairing, trial caps and voice workflow checks. Tests use fabricated metadata. No held-out material, audio or model was acquired or executed. No tests skipped.

`python -m pytest -q -rs -p no:cacheprovider tests/unit/test_asr_fixtures.py tests/unit/test_voice_workflow_eval_cases.py`

In an isolated copy of `next` at `714a5eac` with all three offline changes, 349 tests passed with zero skips. This included the cloud speech guard. The only warning was the existing Pipecat import of deprecated `audioop`.

## Remaining work

Larry and the WS-27 owner still need to approve the comparison set and budget and verify real artifacts, sealed inputs and provenance before a separate benchmark.
