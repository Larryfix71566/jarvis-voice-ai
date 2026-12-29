---
date: 2026-12-27
system: claude
rows: [WS-35]
prs: []
---
# WS-35: what 92 hosted runs say about `WindowVisibilityTests`

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. This is the row's open step for Claude: read `VISIBILITY_WAIT_TRACE` from later hosted runs. No code changed.

Read: the `Swift (macos/MortimerHost)` job of every finished `validate.yml` run from 2026-12-16 to 2026-12-25 that had one, 92 in all. Every one printed `drainLimitHits`, so every one had the 12-10 fix from #510.

## The first show is settled

| Wait | Settled | Median | Longest |
|---|---:|---:|---:|
| `initial-show` (2 per run) | 184 of 184 | 0.52 s | 0.78 s |
| `show-after-orderOut` | 92 of 92 | 0.45 s | 0.67 s |
| `deminiaturize` | 92 of 92 | 0.46 s | 0.62 s |

The limit is 3 s. The original question, activation delay or a covered window, was answered on 12-09: something outside the test hides the app during setup. The pause added then (`settleAfterSetup`) works.

## The minimize step still fails

`testActualWindowHideShowAndDetachUpdateVisibility` failed 3 of 92 runs, each at the assertion that a minimized window reports `false`:

| Run | Branch | Longest event turn | Turns | `drainLimitHits` | Next `false` report |
|---|---|---:|---:|---:|---|
| 49880831732 | `codex/ws05-allowance-20261216` | 8.112 s | 1 | 0 | when the view was detached |
| 51507174812 | `codex/ws40-reconcile-next-20261223` | 8.112 s | 1 | 0 | when the view was detached |
| 51507250411 | `codex/ws40-reconcile-next-20261223` | 8.066 s | 1 | 0 | when the view was detached |

- In all 92 runs one system event held the main thread for 8.0 to 8.2 s after `miniaturize`. The step's limit is 3 s, so the loop gets one turn unless that turn ends early.
- The 12-10 fix runs callbacks that are already queued. In these three failures the queue was drained (`drainLimitHits=0`) and the report was still `true`, so this is not only the late callback found on 12-10. The likely reason is that the window's update had not reached the view by then. The trace does not show that directly.
- In two other runs the loop had a second turn, and both passed.

## Decision for Larry

Should the minimize step get one more check when a single system hold has used up its whole limit? I recommend yes: the test asks whether a minimized window stops animating, not how long the hosted runner takes to minimize it. The cost is that a real delay of one extra turn, about 0.05 s, would no longer fail there. It touches the row's no-timeout-inflation rule, so it was not done.

A fourth red run, 51175421200, failed for a different reason; its `WindowVisibilityTests` passed.

## Next actor

larry: the decision above. claude: the one-line test change if yes.
