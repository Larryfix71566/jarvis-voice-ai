---
date: 2026-12-16
system: codex
rows: [WS-13]
prs: [521]
---
# WS-13 · Daily Brief recommendation intake

Larry authorized this draft in parallel with the scope claim in #518. Merge that claim on `main` before this change on `next`.

The preview selects up to three reviewed public findings for shared allowance and VoxNexus. It checks source, dates, revision and evidence fingerprints, suppresses repeated reports, and renders fixed text. Voice comparisons require comparable published latency data and identify the local gain as unverified.

## Verification

131 tests passed, including suppression of identical reports under newer revisions and existing Daily Brief and checked-send tests. No tests skipped.

`python -m pytest -q -rs -p no:cacheprovider tests/unit/test_brief_enhancements.py tests/unit/test_brief.py tests/unit/test_brief_tool.py tests/unit/test_brief_checked_send.py`

In an isolated copy of `next` at `714a5eac` with all three offline changes, 349 tests passed with zero skips. This included the cloud speech guard. The only warning was the existing Pipecat import of deprecated `audioop`.

## Remaining work

Larry and the Daily Brief owner can review the preview contract. The caller still needs trusted review records and confirmed delivery history. Mail, native payloads, scheduling and delivery remain unchanged.
