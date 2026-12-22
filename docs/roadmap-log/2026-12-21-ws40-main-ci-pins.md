---
date: 2026-12-21
system: claude
rows: [WS-40]
prs: []
---

# Repair the two checks that #553 left failing on main

`allowlist` and `controller-tests` passed on `main` at `5e8e1872` and have failed since #553 merged as `5036346b`. Larry approved this repair in his Claude session on 2026-12-21, including the two fixture hashes.

## What changed

- **Fixture hashes.** #553 edited `tests/unit/test_status_catalog.py` and `tests/unit/test_status_models.py`. Their SHA-256 entries are updated in `sandbox/artifacts.py` and `sandbox/tests/test_reviewed_fixtures.py`. No other pin, pattern or scanner rule changes.
- **WS-40 `Where`.** The merged branch `codex/ws40-main-billing-20261221` was still listed as active. The line now records that the repair landed via #553. The row's status stays `claimed`, because its other work is still open.

## Review of the pinned edits

- Each file holds one credential-shaped marker, before and after #553. Both are synthetic and byte-identical to the reviewed versions. No other credential-shaped text was added.
- The edits follow the billing policy: retired providers are refused before any credential is read or request is sent. New cases cover redirects, changed origins and subscription-only mode.
- The Anthropic catalog tests were removed because that route is now refused. The comparison with the key probe was removed because #553 disabled the probe. Two other tests check that it stays blocked.

## Evidence

All 164 sandbox controller tests passed. The roadmap checker reported 0 errors and 0 warnings. The two edited files and the checker's own tests passed 75 cases with the locked dependencies. No live or paid calls were made, and production was not touched.

## Next actor

larry: merge. `next` has different versions of both test files, so these hashes apply to `main` only.
