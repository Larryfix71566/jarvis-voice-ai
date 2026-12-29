---
date: 2026-12-27
system: claude
rows: [WS-42]
prs: []
---
# WS-42: pasted command output reaches the router

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. This is the follow-up in the WS-42 row: `HANDOFF_ADDENDUM` told the voice model to delegate with `continuation`, which is the router's call once the orchestrator is on.

## What was wrong

The wording was the smaller part. With `JARVIS_ORCHESTRATOR_ENABLED` on, after Larry pasted the output a specialist had asked for:

- The router saw the first 800 characters of up to 20,000, with nothing to say it had been cut. In a 5,800-character example the error on the last line was lost.
- The paste was labelled `USER:`, so it counted as Larry's own words. A model name inside pasted output was accepted as Larry asking for that model.
- The voice model was told to put the output in a task and set `continuation`. `hand_off` has neither; it takes one short note.

## What changed

- `jarvis/agents/orchestration.py`: pasted text has its own `PASTED:` line of up to 4,000 characters, the same as a tool result. When it is longer, the first 1,000 and the last 3,000 are kept, with a count of what was cut between them. It no longer counts as Larry's words.
- `jarvis/prompts.py`: `HANDOFF_ADDENDUM_ROUTED` replaces the one sentence `hand_off` cannot follow. `ORCHESTRATOR_PROMPT` tells the router to copy what the specialist needs from the pasted line into the task.

Nothing changes with the orchestrator off, or with the fast path on: both keep `delegate_task` and the old text.

## Evidence

- New cases use the real `read_clipboard` tool to make the message, so a change to its wording fails them.
- 412 tests in the orchestration, prompt, clipboard and bot wiring files pass. 8 deliberate breaks each fail at least one.

## Not covered

- No real model has read the new wording.
- A task is still limited to 2,000 characters, so a specialist gets the part the router chooses, not the whole output.
- `delegate_task`'s own refusal text, which can come back through `hand_off`, still says to set `continuation`.

## Next actor

larry: merge with the other WS-42 changes on this branch.
