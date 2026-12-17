---
date: 2026-12-16
system: codex
rows: [WS-10]
prs: []
---

# WS-10 · Retain failed extraction pairs

Following #534 (CX-38), Codex changed the legacy poller to commit a failed pair's source identifiers and a fixed error code to the existing admission queue before advancing its cursor. Successful empty extractions add no job. A queue write failure leaves the cursor available for retry. The poller checks the canonical turns, suppresses duplicate submission of recorded and cancelled pairs, and commits before another same-session extraction needs SQLite. Existing successful direct writes retain their at-least-once crash semantics.

Unanswered turns remain separate. The worker claims only the active owner's jobs. Both existing automation switches are required to process jobs. An unavailable route during extraction defers the claim for five minutes without spending a retry attempt. Other errors retain the bounded failure policy. No privacy policy, route, rollout switch or schema changed.

The read-only inventory in `jarvis.memory_recovery.inventory` counts recorded and untracked pairs in a window of up to 500 rows behind the cursor and counts outstanding user turns separately. It returns no text. A historical pair with no queue entry can also represent successful legacy extraction. The counts alone cannot authorize replay.

All 376 tests in `tests/unit/test_memory*.py` and `tests/unit/test_replay_extraction.py` passed in an isolated test environment, including eight new synthetic cases. Tests cover queue failure, restart, disabled processing, replay through completion, cancellation, deletion, isolation between users, route refusal and same-session writes. A log privacy assertion now examines the actual messages to avoid matching IDs in the formatter's source line number.

Larry retains rollout and recovery decisions. The three earlier exchanges have not been reprocessed. Review a qualified confidential route and the existing staged rollout gates before enabling consumption.
