---
date: 2026-12-27
system: claude
rows: [WS-42]
prs: []
---
# WS-42: a Claude CLI kept started for the next routing decision

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. This is package 3 of `MORTIMER_RELEASE_CLOSURE_PLAN.md` §10.9, dispatched to Codex on 2026-12-01 and not started. Larry, in this session, authorized Claude to take roadmap work mapped to Codex.

**Merge order:** the claim that reserves `JARVIS_ORCHESTRATOR_PRESTART_ENABLED` goes into `main` first. It is written but was not published when this log was written.

## A finding the plan did not have

In the text mode this route uses, CLI 2.1.290 and 2.1.291 both exit with an error after 3 seconds if nothing arrives on their input. A plainly waiting process would be dead before most hand-offs. The CLI keeps waiting once it has any first byte, so the waiting process is given `SYSTEM: `, the first eight bytes of every routing prompt, and the rest at the decision. It was still waiting after 75 seconds and had sent nothing.

## What changed

- `jarvis/subscription.py`: `ClaudeTextPrestart` keeps at most one CLI waiting. `_run_async` can finish a request on it; its completion half moved to `_finish_async` with the same steps.
- `jarvis/agents/orchestration.py`: `DecisionPrestart` and `prestart_enabled`. After each hand-off decision the next CLI is started.
- `jarvis/bot/pipeline.py`: the session starts it and its teardown stops it. Building a pipeline without a session starts nothing. `pipeline.py` is not in §10.9's file list; nothing else can stop a process at session end.
- `.env.example`: the new setting.

Nothing changes with `JARVIS_ORCHESTRATOR_ENABLED` off. With it on, `JARVIS_ORCHESTRATOR_PRESTART_ENABLED=0` turns the pre-start off.

- One process serves one decision. A second decision at the same moment starts its own.
- A waiting process that has died, is over 30 minutes old, was started on another day or has other arguments is stopped and the decision starts cold. It is replaced every 30 minutes, because it may have read the sign-in when it started.
- The CLI's arguments are unchanged, so no capability receipt is affected. The route, its gates, the decision, its validation and its failure reasons are unchanged.

## Costs

- One idle CLI for the length of a session: 165 MB of memory on Linux and close to no processor time.
- If Mortimer is killed without its teardown, the closed pipe makes the CLI send what it holds. That is one request containing `SYSTEM: ` and nothing of Larry's.

## Evidence

Linux, Python 3.12, locked dependencies.

- The real CLI through `decide_route`, with a fake API on localhost and no account. Ten decisions each: 2.1.291, median 348 ms cold and 199 ms pre-started; 2.1.290, 339 ms and 200 ms. About 150 ms saved. The design's estimate for the Mac was up to 470 ms.
- The request the model receives is the same cold and pre-started, apart from the temporary folder's name and per-run IDs, which also differ between two cold runs.
- Closing sent no request and left no process.
- `tests/unit/test_orchestration_prestart.py`: 23 cases using a real script as the CLI, so process start, pipes, signals and cleanup are real. Five more wiring cases in the two integration files, one of them an added check in an existing test.
- 19 deliberate breaks of the code each fail at least one case.
- Full `tests/unit tests/integration tests/ci`, twice on the same code. Second run: 11,120 passed, 137 skipped, 0 failed. First run: one failure, `test_deadline_includes_admission_wait_and_does_not_create_client` in `tests/unit/test_model_execution.py`, which this change does not touch. That test allows 250 ms to reach the queue. It passed 160 of 160 repeats, half of them on unchanged `next`, and a 300 ms stall added to unchanged `next` gives the same failure. It has little headroom on a slow machine. Both runs have one teardown error that occurs only when the tests run as root.
- `ruff check --isolated --select F` on the changed files: clean.

## Not covered

- The Mac, a signed-in account and a real model. §10.9's check stands: `hand_off_decision` timing on ten two-specialist turns with the pre-start off and on.
- Whether a waiting CLI picks up a sign-in that changed while it waited.

## Next actor

larry: merge the claim into `main`, then this into `next`, then the Mac check. This shares its branch with four other changes from the same session, in separate commits.
