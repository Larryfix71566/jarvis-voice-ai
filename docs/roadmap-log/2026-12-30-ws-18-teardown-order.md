---
date: 2026-12-30
system: claude
rows: [WS-18]
prs: [621]
---
# 2026-12-30: WS-18 the audio engine stops before a failed connection is reported (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-29: "Yes, fix the shutdown order". Claimed in #620 (CX-51).

## Fault

`NativeAudioTransport.teardown` resumed the pending `connect` first, which makes it throw, and stopped the audio engine a few lines later. A caller could see the failure while the engine was still running. `testTheReadyDeadlineFailsTheSessionWhenTheBotNeverAnswers` checks the engine right after the throw, so it passed or failed on timing. It failed on #608 (`f0e5d59`), which changed only roadmap documents.

## Change

- `teardown` resumes the pending `connect` last, after the socket is closed, the engine is stopped and the session state is cleared. Nothing else in it moved.
- New test `testAFailedConnectIsReportedOnlyAfterTheEngineHasStopped`: the stand-in engine takes 0.5 s to stop, so the old order fails it without depending on timing luck. The bodies of the existing tests are unchanged.

## Evidence

The new test was pushed alone first (`cd78aa0`), then the fix (`dc734c1`), so CI runs both orders. The results are in the description of #621.

## Remaining

- If CoreAudio hangs while stopping, `connect` now waits for it instead of throwing first. The next `connect` would already have waited on the same queue.
- Not run in the installed app. No Mac was reachable from this session.
- **Next actor:** larry: merge #621 once its checks are green.
