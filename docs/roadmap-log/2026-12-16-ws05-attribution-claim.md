---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [531]
---

# Private routing and execution attribution registration

The WS-05 amendment connects the existing §5.1 programmes to a staged rollout. The first claim is a payload-free offline projection and synthetic tests. No runtime changes or new shared identifiers are included.

Evidence: at next `0d8449b`, ModelExecutionEvent and ModelExecutionResult already carry task and parent request identities. Events may contain text deltas and results may include provider extras. Neither object is suitable for wholesale logging. Historical records without attribution remain unknown. The acceptance examples are specifications, not executed tests.

Next: Larry merges the registration into main. Codex then implements the two claimed paths on the registered branch into next, after checking conflicts. Runtime collection, storage and model changes require separate coordination.
