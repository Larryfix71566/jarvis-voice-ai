---
date: 2026-11-29
system: claude
rows: [WS-35]
prs: []
---

# Memory graph frame-time self-check compares main-thread work, 2026-11-29

System: Claude (Claude Code cloud session, Larry's Claude Duet channel). Asked by the coordinator after `MemoryGraphFrameTimeTests.testPanAndZoomFrameTimesOnTheDenseHubFixtureMeetTheP95Gate` failed twice on Larry's Mac on 2026-11-28 (about 6:59 PM and 7:15 PM ET) at the sensitivity assert, with every other test passing. Larry deployed `0f72008` with that one test skipped.

## What failed

The assert required the stress graph's whole-span frame p50 to exceed 1.10 × the 4-node control's. Run 1: stress 7.98 ms, control 11.44 ms. Run 2: stress 7.87 ms, control 9.83 ms. The same Swift code passed at 5:52 PM.

## Evidence (from the recorded runs in the repository)

| Run | stress frame p50 | stress main-thread p50 | control frame p50 | control frame p95 |
| --- | --- | --- | --- | --- |
| 2026-09-18 20:44 (`receipts/monitor-ownership-2026-09-18`) | 8.561 | 8.549 | 4.819 | 15.936 |
| 2026-09-18 20:52 (`adaptive-interface/P4-frame-time.json`) | 8.544 | 8.536 | 3.441 | 16.000 |
| 2026-11-12 run 1 (C10 baseline raw) | 8.042 | 8.038 | 4.031 | 15.185 |
| 2026-11-12 run 2 | 7.997 | 7.993 | 3.904 | 15.433 |
| 2026-11-12 run 3 | 8.078 | 8.074 | 3.553 | 14.961 |
| 2026-11-28 failing run 1 (coordinator note) | 7.98 | not seen | 11.44 | not seen |
| 2026-11-28 failing run 2 | 7.87 | not seen | 9.83 | not seen |

- On the stress graph the frame span and its main-thread part agree to within 0.012 ms in every recorded run, so the stress frame is main-thread work.
- The control's frame p95 is 15–16 ms in every recorded run while its p50 is 3.4–4.8 ms. A four-node draw cannot cost 15 ms of work, so part of the control's frames wait for the render server's completion: display pacing.
- On 2026-11-28 the stress p50 matched the 11-12 baseline (about 8 ms) and only the control moved, to 9.8–11.4 ms. The check failed because it compared pacing, not drawing.

The canvas and store sources have not changed since 2026-09-22 (`88b206f`), and the test's measurement code is unchanged since then apart from the hosted-runner skip.

## Change

- The sensitivity assert now compares the main-thread part of the 300 measured frames (stress p50 > 1.10 × control p50). The frame starts at the same instant and ends after that part, so it contains it by construction: main-thread work that grows with the graph is drawing cost inside the frame. A span blind to the drawing would still give ~1.0 and fail. The 1.10 margin and the p95 ≤ 33 ms gate are unchanged.
- The record now also holds the control's main-thread p50/p95, the completion wait (frame minus main-thread part) for both graphs, and each window's screen and maximum refresh rate. The whole-span control figures stay in the record, not gated. The record's note said 1.25×; it now states the 1.10× the code enforces.
- The stress main-thread figures cover exactly the 300 measured frames (the old `suffix(301)` included one extra capture frame).

## Not yet tested

No Swift toolchain in this session, so neither compiled nor run here; CI compiles it (the test itself skips on hosted runners). The control's main-thread p50 has never been recorded, so whether the new assert passes on the Mac is untested. Test: run the test on the Mac a few times and read `sensitivity_control.main_thread_p50_ms` and `stress_over_control_main_thread_p50` in `macos/MortimerHost/.build/interface-fixtures/P4-frame-time.json`.
