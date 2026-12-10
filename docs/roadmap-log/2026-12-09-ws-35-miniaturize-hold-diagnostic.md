---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [510]
---
# 2026-12-09: WS-35 where the 8-second miniaturize hold goes (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-10 03:26 UTC: "continue", after Claude named the miniaturize hold as the next thing to look at. Claim: #466 on `main`.
- **Builds on #508** (branched from its head; merge #508 first).
- **What the latest `next` failure shows** (`3649981`, run 48425586021, line 340): `after miniaturize: flags=--OM- isMiniaturizedAfter=8.265 turns=1 met=false longestTurn=8.264 pumped=8.264`. One turn of the bounded event pump held the main thread for 8.26 s. `isMiniaturized` first read true at the end of that turn, the condition was checked once, the three-second deadline had passed, and the wait ended. The observer's "not visible" report is dispatched asynchronously and read at delivery (`WindowVisibilityReader.swift`), so it had not run yet. The test then deminiaturized at once, so when the queued report ran the window was visible again, and no `false` was ever reported (`VISIBILITY_REPORTS` has no `false` between 2.856 s and 19.001 s). In passing runs the same 8.1-8.2 s turn happens and the report drains in time.
- **Read from code, not observed:** the observer reports the state at delivery time, which is what a visibility observer should do; nothing in this failure shows it reporting a wrong state. The failure is the bounded pump checking its condition once after a turn that ran past the deadline.
- **What this records** (`macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift`, diagnostics only): every call inside the event pump (`nextEvent`, `sendEvent`, `updateWindows`, the run loop) is timed, and any that holds the main thread for 0.5 s or more is printed as `VISIBILITY_SLOW_CALLS` with the event type, subtype and window; `VISIBILITY_APP_EVENTS` gains will/did miniaturize and did deminiaturize, and marks around `miniaturize`, `deminiaturize` and the following show. No call order, wait, bound or assertion changes.
- **Noted:** #506, which this session asked not to be merged after its run refuted it, was merged at 02:36:37 UTC, one second before Claude's close request. It is harmless: the test's window is not made key, and the test does not measure key status.
- **Not tested here:** no Swift toolchain in the session; this PR's hosted Swift job is the run.
- **Result** (`90c5768`, hosted job 148873293490; 838 tests, 0 failures; the test passed):
  - `miniaturize(nil)` returns in 2 ms; `willMiniaturize` is posted at 4.296 s. The next `nextEvent` call inside the pump then holds the main thread for **8.047 s** (`VISIBILITY_SLOW_CALLS nextEvent at=4.291 held=8.047`), the only pump call over 0.5 s in the whole test. The observer's `false` arrives at 12.339 s, right after it returns.
  - `deminiaturize(nil)` returns in 1 ms; the `orderFrontRegardless` that follows holds the main thread for **6.048 s** (12.347 → 18.395 s) outside the pump. The wait after it settles in 0.435 s.
  - So both holds are inside AppKit on the main thread around minimizing and restoring the window: the minimize while the pump fetches the next event, the restore inside the window's order-front. Which animation or window-server exchange it is was not identified; the hold is in system code, not in the test or app code.
  - `didMiniaturize` and `didDeminiaturize` were not observed in this run, although `willMiniaturize` was and `isMiniaturized` changed. Why is untested.
- **Next actor:** Larry: decide the fix (see the PR conversation). Merge #508 first.
