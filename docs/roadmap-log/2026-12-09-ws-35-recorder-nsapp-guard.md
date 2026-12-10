---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [this PR]
---
# 2026-12-09: WS-35 `AppEventRecorder` no longer crashes when the window test runs alone (Claude)

- **System:** Claude (Claude Code cloud session).
- **Request:** fix the recorder crash Codex reproduced on Larry's Mac at `271d474` (#506's merge into `next`) by running `testActualWindowHideShowAndDetachUpdateVisibility` alone. Claim: #466 on `main` (the hosted `WindowVisibilityTests` leftover); branch cut from `origin/next` at `271d474`.
- **Cause (from the code at `271d474`):** `AppEventRecorder.start()` ends with `note("recording")`, and the test calls it before `prepareVisibleWindowServer()`, the first read of `NSApplication.shared`. `NSApp` is an implicitly unwrapped global that stays nil until that read, so `appState()` (line 485) unwraps nil on `NSApp.isHidden`. In the full suite, earlier tests have already created the application, which is why all nine hosted checks passed.
- **Change:** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift`, `AppEventRecorder` only:
  - `appState()` reads `NSApp` through `guard let`; when it is nil the line records `application not initialized` (plus the frontmost application, which needs no `NSApp`).
  - `record()` reads `NSApp?.currentEvent` for the `willHide` detail, so it cannot crash on the same nil.
- **Unchanged:** the recorder still starts before the activation policy changes and keeps recording during startup; the three-second bound, every wait, steadiness requirement, skip condition and assertion; every other test.
- **Not run by Claude:** this session has no Swift toolchain, and it cannot run commands on Larry's Mac (no Mac shell is available to it, and Claude never runs `git` against the Mac repo, which checking out this branch there needs). The two Mac runs below are still to do, from this PR's head commit:

  ```
  swift test --package-path macos/MortimerHost --filter WindowVisibilityTests.testActualWindowHideShowAndDetachUpdateVisibility
  swift test --package-path macos/MortimerHost
  ```

- **What the isolated run should show if the fix works:** no crash; the first `VISIBILITY_APP_EVENTS` entry reads `recording application not initialized front=…`, and the next one (`prepared`) shows `hidden=… active=… policy=0`. The recorder crash and the window-visibility result are separate outcomes: if the test survives but a visibility assertion fails, the failing phase and the `VISIBILITY_APP_EVENTS` and `VISIBILITY_WAIT_TRACE` lines go in a follow-up log.
- **Next actor:** larry or codex: run both commands on the Mac from this PR's head commit and record the commit, the isolated result and the full-suite totals. larry: merge.
