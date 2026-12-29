---
date: 2026-12-27
system: claude
rows: [WS-42]
prs: []
---
# WS-42: a routing eval for the orchestrator

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. The row lists "the routing eval through the orchestrator" as untested, and the split design asks for one that scores the router's picks on the existing cases. There was no way to run it: `routing_eval.py` drives `delegate_task` only.

## What it does

`tests/evals/orchestration_eval.py` sends the 58 cases in `cases.yaml` that expect a specialist to `decide_route` with the production prompt, model and checks, and compares the picks. It reports accuracy, accuracy per specialist, and the median and 90th-percentile decision time. It exits 0 at 90% or better, the existing threshold.

- One real call on the Claude subscription per case. No specialist or tool runs, and usage rows go to a temporary database.
- The other 28 cases (direct tools, clarifying questions, plain answers) are left out: the voice model settles those before it hands off, and this does not test the voice model.
- `--prestart` keeps a CLI waiting between cases as a session does, so a run with and one without give the pre-start comparison without any speech.

## Evidence

`tests/unit/test_orchestration_eval.py`: 8 cases with a script standing in for the CLI, through the real routing code. **The eval itself has not been run:** this session has no Claude sign-in, so there is no accuracy or timing figure yet.

## Next actor

larry or codex, on the Mac, from the repository root:

    RUN_LIVE=1 .venv/bin/python -m tests.evals.orchestration_eval
    RUN_LIVE=1 .venv/bin/python -m tests.evals.orchestration_eval --prestart

That is 116 subscription calls. Add `--only weather` to try a few first.
