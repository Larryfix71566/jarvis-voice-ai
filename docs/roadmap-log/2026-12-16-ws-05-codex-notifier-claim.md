---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [547]
---

# WS-05 · Isolate the non-live test process from reminder polling

Larry asked Codex to fix the storage test failure on [#544](https://github.com/Larryfix71566/jarvis-voice-ai/pull/544). This claim covers the shared test setup and its isolation regression only. WS-27 owns the evaluator. WS-34 retains all admin implementation. No shared identifiers are needed.

At `230f820e`, [the hosted job](https://github.com/Larryfix71566/jarvis-voice-ai/actions/runs/49973766135/job/154038102799) failed at `tests/unit/test_storage_context.py:55` because the temporary fallback database already existed. It captured a reminder lookup error but did not identify the writer. In a disposable process, Codex synchronized one real admin reminder poll with the unchanged test. SQLite recorded the first fallback open on `reminder-notifier` through `tick_once → peek_due_reminders → get_conn`. The assertion failed at line 55. Disabling automatic startup before importing the admin module produced no fallback open and the test passed. This reproduces the mechanism without proving thread identity on GitHub.

Larry decides whether to merge the claim. After it lands, Codex can set the existing switch explicitly in the non-live bootstrap before collection. Check that an inherited enabled value cannot start the thread, the live branch preserves its caller's setting without contacting services, and explicit notifier tests still run. Keep both file assertions intact. Verify on the enhanced branch and record the hosted result separately. A green retry alone does not repair this race.
