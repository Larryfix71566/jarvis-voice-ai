---
date: 2026-12-09
system: claude
rows: [WS-35]
prs: [508]
---
# 2026-12-09: WS-35 does the test's setup trigger the outside hide? (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-10 02:37 UTC: "yes", to running the setup-pause diagnostic and closing #506. #506 is closed. Claim: #466 on `main`.
- **Background:** #503 showed the hosted test app being activated, losing activation to Finder, then hidden by a hide/show event from outside the process for about 2.5 s. #506 showed the window without `makeKey` and the same sequence happened (job 148835078523), so making the window key is not the trigger.
- **Change (diagnostic):** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift`, `testActualWindowHideShowAndDetachUpdateVisibility`: after the setup (activation policy to regular, `finishLaunching()`) and before the fixture window is created, the test pumps events for 3 s and records `setup-pause-end`. No bound, wait condition, skip or assertion changes; the test gets 3 s longer.
- **What the run decides:** if `didBecomeActive`, `willHide` and `didUnhide` all appear before `setup-pause-end`, the setup triggers them and the fixture window is not involved; the first show should then settle quickly. If they appear only after `show-call`, the window's appearance triggers them.
- **Not tested here:** no Swift toolchain in the session; this PR's hosted Swift job is the run.
- **Next actor:** Claude: read the run and report.
