---
date: 2026-12-30
system: claude
rows: [WS-18]
prs: [620]
---
# 2026-12-30: WS-18 claim for the audio shutdown order (Claude)

- **System:** Claude (Claude Code cloud session). Registration only; no code.
- **Go-ahead:** Larry, 2026-12-29: "Yes, fix the shutdown order".
- **Fault:** when the bot never answers, `NativeAudioTransport.teardown` calls `resumeReady`, which makes `connect` throw, and stops the audio engine a few lines later. A caller can see the failure while the engine is still running. `testTheReadyDeadlineFailsTheSessionWhenTheBotNeverAnswers` checks the engine right after the throw, so it depends on which happens first. It failed on #608 (`f0e5d59`), which changed only roadmap documents.
- **Claimed:** the order of steps in `teardown`, plus one regression test, on `claude/ws18-teardown-order-20261230` into `next` (CX-51).
- **Next actor:** larry: merge this claim. claude: then open the fix.
