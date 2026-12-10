---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [506]
---
# 2026-12-09: WS-35 the flaky window test shows its fixture without activating the app (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Claude asked on 2026-12-10 01:41 UTC whether to change the flaky test to show its window without activating the app; Larry answered at 02:02 UTC: "merged" (after merging #503). Claim: #466 on `main`.
- **Cause being addressed:** #503's `VISIBILITY_APP_EVENTS` (hosted job 148820573537) showed `makeKeyAndOrderFront` activating the test app, Finder taking activation back 18 ms later, and the system hiding the app with a hide/show event from outside the process (no caller in this code, no Apple event) for about 2.5 s. That hidden period is what kept the first show near its three-second bound.
- **Change:** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift`, `testActualWindowHideShowAndDetachUpdateVisibility` only: its three shows (initial, after order-out, after deminiaturize) use a new `showWithoutActivating` (`orderFrontRegardless` at floating level, no `makeKey`). The shared `show` and the other tests, two of which test recovery from an application hide, are unchanged. No wait, bound, steadiness requirement, skip or assertion changes; the recorder from #503 stays, so the run shows whether the hide still happens.
- **Not tested here:** no Swift toolchain in the session; this PR's hosted Swift job is the first run. Whether avoiding activation prevents the hide is the hypothesis this run tests: `VISIBILITY_APP_EVENTS` should show no `didBecomeActive`, no `willHide`, and the first show settling in well under a second. If the hide still appears, the hypothesis is wrong.
- **Not addressed:** the ~8 s main-thread hold after `miniaturize` (the line-340 failure on `3649981`). That is a separate step.
- **Result: hypothesis refuted** (this PR at `d3e9a1c`, hosted job 148835078523; 838 tests, 0 failures). Without `makeKey` the app still became active (0.184 s, 120 ms after the show), resigned (0.238 s), and was hidden by the same outside hide/show event (0.244 s, same stack, AppKit-defined subtype 2, no Apple event) until 2.677 s. The first show settled at 3.090 s. The activation does not come from making the window key.
- **Next actor:** Larry: do not merge; this PR changes nothing that matters.
