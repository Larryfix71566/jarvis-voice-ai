---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [503]
---
# 2026-12-09: WS-35 hosted `WindowVisibilityTests`: record what hides the app (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-10 01:30 UTC: "find what hides the app". Claim: #466 on `main`.
- **What #480's trace showed** (hosted job 147179097321, the test passing in that run): during the first show the window is visible and unoccluded throughout, but the application is hidden from 0.123 s to 2.638 s, and is never active. The wait calls `unhideWithoutActivation()` on each of about 40 samples; none takes effect. Once the app unhides, the window settles in 0.36 s. So the slow first show is the test process's own application being hidden.
- **What is ruled out by reading the code:** no in-process hide runs before this test. The only `hide` calls in `macos/MortimerHost` are in two other tests of the same suite (`WindowVisibilityTests.swift`, the application-hide recovery tests), and this test is the first of its suite on every hosted run on record; the two suites before it (`VoiceWaveRenderingTests`, `WeatherCardTests`) call no hide. The app's own sources call none.
- **Still open, and what this PR records:** who sends the hide, and why unhiding does not take. `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift` gains `AppEventRecorder`, started before the activation policy changes, and prints `VISIBILITY_APP_EVENTS` on every run:
  - every will/did hide and unhide and every activate/resign of the test app, each with hidden/active/policy and the frontmost application;
  - for each hide, the current event, the current Apple event with its sender PID, and the call stack. The hide notification is observed synchronously (`queue: nil`), so an in-process caller appears in the stack; a stack that is only event dispatch, with an Apple event, means the request came from outside the process;
  - workspace activate, deactivate, hide, unhide and launch notifications for every application, so another app taking the front shows by name and PID.
- **Unchanged:** every wait, bound, steadiness requirement, skip and assertion.
- **Not tested here:** no Swift toolchain in the session; this PR's hosted Swift job is the first build and the first trace.
- **First hosted run (this PR at `331f772`, job 148820573537; 838 tests, 0 failures):**
  - `0.004` the activation policy goes from prohibited (2) to regular (0); `0.020` the fixture window is shown with `makeKeyAndOrderFront`.
  - `0.089` the test app becomes active; `0.107` it resigns active; Finder is the frontmost app before, during and after, and no other app activates or launches.
  - `0.116` the hide arrives. Its stack has no caller in the test or app code: `pumpEvents` → `nextEventMatchingMask` → `_DPSNextEvent` → `SendEventToEventTarget` → `_hideShowHandler` → `-[NSApplication _doHideMaybeFakingIt:]`. The current event is AppKit-defined subtype 2 (application deactivated) and there is no Apple event. So the hide is a system hide/show event delivered to the process, not a call from this code and not AppleScript.
  - `0.187` hidden; `2.561`–`2.563` unhidden. The window settles 0.4 s later.
- **Proven:** the hide comes from outside the process, right after the system hands activation back to Finder. **Not proven:** why the system hides the test app, and whether the unhide at 2.56 s is the test's own `unhideWithoutActivation()` finally taking or the system releasing it (no stack is recorded for unhide).
- **Next actor:** Larry: merge, and decide the fixture change (see the PR conversation).
