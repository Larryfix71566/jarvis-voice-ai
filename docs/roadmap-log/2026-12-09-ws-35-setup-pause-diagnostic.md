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
- **Diagnostic result** (first commit of this PR, `ba86775`, hosted job 148851009435; 838 tests, 0 failures). With a 3 s pause after setup and no window on screen: the app became active at 0.135 s, resigned at 0.171 s and was hidden from outside at 0.179 s (same stack and event as #503). It was still hidden when the pause ended at 3.024 s, and unhid 57 ms after the window was shown, on the test's first request. The first show settled in 0.495 s, against 2.3-3.1 s in every earlier run. So the setup (regular activation policy plus `finishLaunching()`) triggers the hide; the window does not. That unhide requests are ignored for about 2.4 s after the hide fits all four runs but is not proven.
- **Go-ahead for the fix:** Claude asked at 02:52 UTC whether to turn the fixed pause into a bounded settle step that waits for the app to be unhidden before the window is created; Larry answered at 02:59 UTC: "yes".
- **Change:** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift`, `testActualWindowHideShowAndDetachUpdateVisibility` only. The fixed 3 s pause is replaced by `settleAfterSetup`: before any fixture exists, it pumps events until the app has stayed unhidden for 0.75 s (three times the latest post-setup hide seen, 0.244 s), unhiding it whenever it is hidden, with a 6 s limit. It never fails the test; if the limit passes, the fixture's own assertions decide. It records `setup-settle settled=… elapsed=… hiddenSpells=…` in `VISIBILITY_APP_EVENTS`. The window's three-second bound, every wait condition, skip and assertion are unchanged.
- **Expected:** on the hosted runner, about 3 s of settle and a first show well under 1 s. On a Mac where no hide comes, 0.75 s of settle.
- **Not addressed:** the ~8 s main-thread hold after `miniaturize`, the cause of the latest `next` failure (line 340, `3649981`).
- **Not tested here:** no Swift toolchain in the session; this PR's hosted Swift job is the first run of the settle step.
- **Settle-step run** (`1fab78c`, hosted job 148861158822; 838 tests, 0 failures): the same outside hide arrived 0.132 s after setup; `setup-settle settled=true elapsed=4.722 hiddenSpells=1`; the first show then settled in 0.464 s (its three-second bound unchanged). The rest of the test is as before, including the 8.19 s hold after `miniaturize`. One run.
- **Next actor:** Larry: merge.
