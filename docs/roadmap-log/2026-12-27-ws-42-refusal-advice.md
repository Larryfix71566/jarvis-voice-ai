---
date: 2026-12-27
system: claude
rows: [WS-42]
prs: []
---
# WS-42: a blocked retry told the voice model to use an argument it does not have

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs.

When a request repeats a failed one too closely, the refusal ends "include it in the task and set continuation to true". That is right for `delegate_task`. With the orchestrator on, the refusal comes back through `hand_off`, whose voice model writes no task and has no `continuation`. It now says to call `hand_off` again.

The change is in `jarvis/agents/orchestration.py`, where step results are combined. `delegate.py` and the guard itself are unchanged, and only results that start `REFUSED:` are touched. The tests go through the real `delegate_task` handler, so rewording that sentence there fails them rather than quietly bringing the old advice back.

Not checked with a live voice model.

## Next actor

larry: none beyond merging.
