---
date: 2027-01-01
system: claude
rows: [WS-18]
prs: [629]
---
# 2027-01-01: WS-18 claim for the ping test that fails on slow machines (Claude)

- **System:** Claude (Claude Code cloud session). Registration only; no code.
- **Go-ahead:** Larry, 2027-01-01: "Yes", to making this test reliable. The CX-51 claim left existing tests unchanged, so this widens it by one test.
- **Fault:** `testASilentServerIsGivenTheReadyDeadlineBeforeTheStallWatchdogExists` sleeps 0.7 s and then expects more than 5 pings sent 0.05 s apart. On a slow runner the repeating timer skips beats. It counted exactly 5 on `next` at `e3dd24d`, and 3 on #597 at `13c23c9`.
- **Claimed:** that one test, on `claude/ws18-ping-test-20270101` into `next`.
- **Next actor:** larry: merge this claim. claude: then open the fix.
