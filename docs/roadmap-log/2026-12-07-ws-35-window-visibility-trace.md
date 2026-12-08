---
date: 2026-12-07
system: claude
rows: [WS-35]
prs: [480]
---
# 2026-12-07: WS-35 hosted `WindowVisibilityTests`: the slow phase is the initial show; trace on every run (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-08 02:53 UTC: "continue closing items". Claim: #466 on `main`.
- **What #470's diagnostics showed (three hosted runs, all passing):**

  | Run (job) | Commit | initial show settled at | first `true`, `false`, second `true` | miniaturize turn | deminiaturize call |
  |---|---|---|---|---|---|
  | 147159844675 | `8437eba` | 2.798 s | 0.109, 0.197, 2.379 | 8.135 s | 6.079 s |
  | 147167193322 | `c967b6b` | 2.288 s | 0.090, 0.170, 1.896 | 8.127 s | 6.046 s |
  | 147167251464 | `4f47487` | 2.994 s | 0.078, 0.156, 2.638 | 8.182 s | 6.068 s |

  - The initial show is the wait that runs out of room: it settled 6 ms inside its 3-second bound in one run. The observer reports visible, then not visible about 80 ms later, then visible again 1.7 to 2.5 s after that. This refutes #470's inference that the lone line-85 failures were the wait after deminiaturize; that wait settled in 0.41 to 0.48 s every time.
  - Miniaturize and deminiaturize are steady main-thread holds of about 8.1 s and 6.1 s. They make the test slow but did not come near failing in these runs.
  - The failure on `e3317a0`'s push to `next` (run 47127337310) happened before the diagnostics existed. The push of `e4339fd` (#469's merge, job 147164801178) failed the same line 85 at 18.818 s; it carried #470's code, but that PR's own log file was merged without it printing a phase on that run, so it is not in the table.
- **Not established:** why the window goes not-visible for ~2 s right after the first show. The per-sample trace that names it (flags for app hidden, visible, unoccluded, miniaturized, app active) was printed only on failure.
- **Change:** `macos/MortimerHost/Tests/MortimerHostTests/WindowVisibilityTests.swift` prints `VISIBILITY_WAIT_TRACE` on every run, pass or fail, with `settled=`. Nothing else changes: no skip, bound, steadiness requirement or assertion condition.
- **What the next runs decide:** if the gap's samples show `A` absent until the second `true`, the delay is the process becoming an active regular app (this test runs first in its suite and is the first to switch the activation policy), which is fixture setup, not the behaviour under test; waiting for activation before the first `show` would then be a fixture fix. If `A` is present and `O` is absent, the window itself is occluded and the cause is elsewhere. Either way, changing where the bound starts is Larry's call under the row's "no timeout inflation" rule.
- **Seen in passing, not in this programme:** `tests/unit/test_admin_plan.py::test_duplicate_plan_start_claim_survives_loss_of_live_job_slot` failed once on the `e4339fd` push (`assert 'unknown' == 'completed'`, job 147164801257) and passed on the next three pushes. #469 changed no Python.
- **Next actor:** Larry: merge. Claude: read the traces from this PR's run and the next pushes to `next`.
