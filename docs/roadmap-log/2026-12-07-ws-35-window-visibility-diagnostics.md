---
date: 2026-12-07
system: claude
rows: [WS-35]
prs: [470]
---
# 2026-12-07: WS-35 hosted `WindowVisibilityTests` failure: evidence so far, diagnostics added (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2). The hosted logs were read by a helper; the main thread read the diff line by line.
- **Go-ahead:** Larry, 2026-12-08 02:13 UTC: "you can take it all". Claim: #466 on `main`.
- **Cause: not established.** This PR changes no behaviour of the test. It adds timing and state output so the next hosted run, pass or fail, says where the time goes.
- **Evidence from 79 hosted MortimerHost job logs since 2026-11-11 (67 passes, 12 failures of `testActualWindowHideShowAndDetachUpdateVisibility`):**
  - 3 failures in the 45 most recent runs: `e3317a0` (run 47127337310, line 85), `a7a14fe` (run 46724704127, line 184) and `7ed2940` (run 46713877168, line 184).
  - The suites before it are the same in every run, pass or fail (`VoiceWaveRenderingTests`, then `WeatherCardTests`), and the one line the test prints (`VISIBILITY_FIXTURE ... occlusion=8194`) is identical in passing and failing logs. So leftover windows from earlier suites do not separate a pass from a fail on current `next`. The three #376 failures (11-17 and 11-18, 21.0 to 23.4 s, `VoiceWaveRenderingTests` at 32 to 37 s) were a different signature, and that one was fixed.
  - The test takes 17.1 to 18.7 s on the hosted runner when it passes; three Mac logs under `docs/` record 1.48 to 1.65 s. The other tests on the same fixture take 1.1 to 1.5 s on the runner. The steps only this test has are order-out and re-show, miniaturize, deminiaturize and detaching the content view.
  - Five of the nine ordinary failures are the assertion after miniaturize (old line 184: the window is miniaturized, the observer's last report is still `true` when the three-second pump ends). Four are the settle assertion alone (old line 85), which three different waits share, so those logs cannot say which wait failed.
  - Inferred from durations, not observed: the lone line-85 failures are the wait after deminiaturize, and both transitions run close to the three-second bound on the runner.
- **Change:** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift` only. Each wait gets a phase name that appears in the failure message; the bounded pump records its turns and its longest turn; the test prints `VISIBILITY_PHASES` (seconds per step), `VISIBILITY_REPORTS` (each observer report with its time) and `VISIBILITY_WINDOWS` (this process's other windows) on every run, and `VISIBILITY_WAIT_FAILED` with a per-sample trace on a failed wait. No skip, no bound, no steadiness requirement and no assertion condition is changed; `WindowVisibilityReader.swift` is untouched.
- **First hosted run with the diagnostics (this PR at `8437eba`, job 147159844675; the test passed in 18.138 s, 818 tests, 0 failures):**
  - `miniaturize-reported=8.135{turns=1 ... longestTurn=8.135}`: after `miniaturize`, the first run-loop turn held the main thread for 8.1 s, and the observer's `false` arrived at the end of it (`false@11.488`). The three-second pump did not stop the wait at three seconds, because one turn outlasted it; the test passed because the report had drained when that turn ended. The old line-184 failure fits a run where it had not.
  - `deminiaturize-show-call=6.079`: the synchronous deminiaturize and show took 6.1 s; the wait after it settled in 0.476 s. So about 14.2 of the 18.1 s is two main-thread holds inside AppKit's miniaturize and deminiaturize.
  - `show-settled=2.798{phase=initial-show ... brokenStreaks=1}` with `VISIBILITY_REPORTS false@0.078 true@0.109 false@0.197 true@2.379`: the first show reported visible, then not visible, and visible again only at 2.4 s, settling 0.2 s inside the three-second bound. In this run that wait, not the one after deminiaturize, is the one nearest its bound, which contradicts the inference above. One run; not yet a pattern.
  - `VISIBILITY_WINDOWS otherAppWindows=1 visibleOthers=0`: no other visible window in the process.
- **Not tested here:** nothing was compiled locally; this PR's hosted Swift job was the first build, and it passed.
- **Left:** read `VISIBILITY_PHASES` from hosted runs. A fix that moves where the three-second bound starts in the miniaturize or deminiaturize phase bears on the row's "no timeout inflation" rule and needs Larry's decision.
- **Next actor:** Larry: merge. Claude: read the phase timings from this PR's run and the next few `next` pushes.
