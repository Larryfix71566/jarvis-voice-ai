---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [509]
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

- **Hosted full suite (this PR at `bb162d2`, job 148855411838, `Swift (macos/MortimerHost)`, GitHub `macos-26-intel` runner, not Larry's Mac): 838 tests, 11 skipped, 1 failure.** The other eight checks passed.
  - **Recorder crash: does not occur, but this run does not exercise the fix.** The first recorder line is `0.002 recording hidden=false active=false policy=2 front=Finder(418)`, so `NSApp` already existed (earlier suites created it) and the new nil branch never ran. Only the isolated Mac run tests the guard.
  - **Window visibility: fails**, `WindowVisibilityTests.swift:210`, phase `initial-show`: "The owned fixture must settle visibly within the original three-second bound [phase=initial-show turns=49 met=false longestTurn=0.159 pumped=3.032 samples=49 firstSteadyAt=0.117 brokenStreaks=1]". The later phases settled (`show-after-orderOut` 0.430 s, `deminiaturize` 0.487 s); `miniaturize-reported` again took 8.082 s.
  - `VISIBILITY_APP_EVENTS` (stack shortened): `0.027 show-call` · `0.128 didBecomeActive` · `0.159 didResignActive` (Finder front throughout) · `0.166 willHide currentEvent=type:13,subtype:2 appleEvent=nil`, stack `pumpEvents` → `nextEventMatchingMask` → `_DPSNextEvent` → `SendEventToEventTarget` → `_hideShowHandler` → `-[NSApplication _doHideMaybeFakingIt:]` · `0.289 didHide` · `1.810 didResignActive` · `2.711 willUnhide` · `2.713 didUnhide` · `3.931 show-settled`.
  - `VISIBILITY_WAIT_TRACE phase=initial-show settled=false`: `0.050 -V---` · `0.117 -VO-A steady=0.000` · `0.274 H-O--`, then `HVO--` (app hidden) on every sample to `2.682` · `2.747 -VO-- steady=0.000` … `3.032 -VO-- steady=0.285`, where the bound ran out.
  - This is the same outside hide recorded under #503 and #506 (AppKit-defined subtype 2, no Apple event, no caller in this code). This PR changes nothing on that path: when `NSApp` is set, the recorder produces the same text as before.
- **What the isolated run should show if the fix works:** no crash; the first `VISIBILITY_APP_EVENTS` entry reads `recording application not initialized front=…`, and the next one (`prepared`) shows `hidden=… active=… policy=0`. The recorder crash and the window-visibility result are separate outcomes: if the test survives but a visibility assertion fails, the failing phase and the `VISIBILITY_APP_EVENTS` and `VISIBILITY_WAIT_TRACE` lines go in a follow-up log.
- **Next actor:** larry or codex: run both commands on the Mac from this PR's head commit and record the commit, the isolated result and the full-suite totals. larry: merge. The hosted `initial-show` timing failure stays open under the existing leftover (the outside hide, and the 8 s `miniaturize` hold); a fix that moves where the three-second bound starts still needs Larry's decision.
