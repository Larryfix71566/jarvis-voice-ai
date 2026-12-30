---
date: 2026-12-30
system: claude
rows: [WS-35]
prs: [622]
---
# WS-35: the memory-graph render test waits by the clock, with its neighbours' 20 s bound

System: Claude (Claude Code cloud session). Session: https://claude.ai/code/session_01EHREETW5Fa98rnR6eRJauo. Asked for by Larry on 2026-12-30: "Approved, open a PR for the flaky test". Recorded under WS-35 because that row holds the macOS Swift CI job (B1); its Scope does not name this test file.

- **Why.** `MemoryGraphRenderingTests.testGraphLayoutsRenderAtCompactAndWideSizes` failed at line 21, `XCTAssertFalse(store.loading)`, in 7 of 9 failed `Swift (macos/MortimerHost)` jobs examined from 12-28 and 12-29, on several branches including `next`. One was PR #611's first attempt, which changed no Swift; its retry passed. `2026-12-28-ws-37-unwritten-tests.md` had already recorded the test's limit as a weakness on slow runners.
- **Cause.** The test polled 600 times at 5 ms, nominally 3 s, for a layout of up to 500 nodes and 2,000 edges. In #611's failed job the test went on to write all three snapshots, and the layout stress test just before it took 12.5 s against 8.1 to 8.9 s in three passing jobs. That fits a slow runner; the load time itself was not logged, so it is an inference.
- **Change.** Test only. The wait is a 20 s deadline on a monotonic clock. `MemoryGraphFrameTimeTests` already allows 20 s for the same load, and `MemoryGraphClosureC3Tests` polls for a nominal 20 s. Each graph's load time is printed, and a timeout names the graph's size and the time waited. Every assertion is kept, nothing is skipped or retried, and the wait still ends as soon as loading does.
- **Trade-off.** This raises a time limit. The test never set out to check speed, but it will no longer fail when a load takes between 3 and 20 s; the printed times are there so a slowdown can be seen.
- **Not done.** Not compiled or run before the PR: there is no Swift toolchain in this container, so CI's Swift job is the first build. A pass there does not prove the flake is gone, since the old test also passed on faster runners.
- **Unchanged.** `WindowVisibilityTests.testActualWindowHideShowAndDetachUpdateVisibility`, which failed in two of the nine jobs, is a separate problem under its own no-timeout-inflation rule. Other graph tests with shorter waits were not seen failing.
- **Rollback.** Revert the commit.
- **Next.** larry: merge if the checks are good.
