---
date: 2026-12-27
system: claude
rows: [WS-05]
prs: []
---
# WS-05: the test suite no longer starts the reminder poller

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. Claim: #547 on `main`, assigned to Codex and not built. Larry, in this session, authorized Claude to take roadmap work mapped to Codex.

## Cause

Importing `jarvis.admin.server` starts a daemon thread that polls reminders every 30 seconds until the process ends. In a test run it opens whatever `JARVIS_DB_PATH` names at that moment. When that was the storage test's temporary fallback path, the poll created the file the test asserts is absent (`tests/unit/test_storage_context.py`, seen on #544). With no path set, it opens the checkout's own `data/jarvis.db`.

## What changed

- `tests/conftest.py` sets the existing `JARVIS_REMINDER_NOTIFICATIONS_ENABLED` switch to `false` before collection. It is assigned, so an enabled value in the shell does not win. With `RUN_LIVE=1` the caller's value is kept.
- `tests/unit/test_suite_isolation.py`: six new cases, each in a fresh process. The real sidecar import does not start the poller with the switch unset, `1` or `true`. A live run keeps an unset, `1` or `false` switch; only `conftest.py` runs there, so no service is contacted.
- Unchanged: the storage test's assertions, the notifier's own tests, production defaults, CI workflows and the WS-27 evaluator.

## Evidence

Linux, Python 3.12, locked dependencies.

- The failure, reproduced: the same real thread polling every 2 ms instead of every 30 s made the storage test fail 3 of 3 times, at the assertion the hosted job hit. With the change it passed 3 of 3, with the switch exported as `1`.
- Without the `conftest.py` change, the three sidecar cases fail and the other five in the file pass.
- Full `tests/unit tests/integration tests/ci` run with the WS-40 changes on this branch and the switch exported as `1`: 11,037 passed, 137 skipped, 0 failed, one teardown error that occurs only when the tests run as root (`owned_pilot_source`).
- `ruff check --isolated --select F` on both files: clean. `scripts/check_roadmap.py`: 0 errors.

## Not covered

- The hosted job on #544 did not record which thread wrote the file. This removes the mechanism that reproduces it; it does not prove that was the cause there.
- The same import also starts the key-health probe threads (`jarvis/keyhealth.py`). Not changed here: it is outside the claim.
- Not run on the Mac.

## Next actor

larry: merge into `next`. This slice shares its branch with the WS-40 misnamed-tool fix, in a separate commit.
