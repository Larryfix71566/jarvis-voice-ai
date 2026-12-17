---
date: 2026-12-16
system: codex
rows: [WS-17, WS-40]
prs: [530]
---

# Deployment verification and subscription enforcement assignments

The claim proposes two separate changes against next. Larry retains merges. No configuration, production files or runtime behavior change here.

## Evidence

The first verification of 0d8449b lost its checkout during the phone suite when a second deployment reused the same path. The second run skipped four phone authority cases and three display cases. Both stopped in Phase A. A separate checkout with the native helper, extended display and isolated live checks passed 11,517 tests with zero skips. The deployment receipt at 21:50:51 EST recorded 0d8449b for both production and the app.

The isolated live test ledger recorded only subscription usage. That evidence covers the tested cases. Production was configured for legacy access with subscription text and tools enabled. A mode name alone cannot establish whether every route prevents paid fallback.

## Next actors

After Larry merges the claim, Codex can submit separate changes to next. WS-17 needs tests for concurrent entry, workspace ownership, incomplete results and skipped cases. WS-40 needs an offline route inventory and regression cases proving refusals before transport. Distinguish inference, speech and external services. No paid probes or changes to live accounts.
