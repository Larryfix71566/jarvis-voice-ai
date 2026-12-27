---
date: 2026-12-27
system: claude
rows: [WS-38]
prs: []
---
# WS-38: which tools only read, and which change something

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. This is the step the request-resolution design note puts before the attempt ledger (3B): it calls side-effect tagging most of that work. **The ledger is not built and nothing uses this table yet**, so nothing Mortimer does changes.

## What was added

`jarvis/tool_effects.py` lists every tool a specialist or the voice model can call as `read`, `spend` (uses a limited allowance), `write`, `send` or `self-edit`. `may_repeat(names)` answers the ledger's question: did a run change nothing, so the request can be tried another way without asking? A tool that is not listed counts as a change.

Reading each tool's code, not its name, moved some:

- `get_due_reminders` marks what it returns as delivered, so a second call returns nothing. It is `write`.
- `read_clipboard` uses up the one read Larry allowed. It is `write`.
- `status_subscription`, `system_status`, `web_search` and the two screen-viewing tools use a limited allowance or a model call. They are `spend`.

## Difference from the design note

The note suggests annotations on each MCP tool plus a table for the voice model's own tools. This is one table for both. Annotations would touch 15 servers, and a server would be vouching for itself. No tool description or menu changes here, so no tool receipt is affected.

## Evidence

`tests/unit/test_tool_effects.py`, 19 cases. It asks each configured server for its real tools and fails if one is missing from the table, listed twice or no longer exists, so a new tool cannot be added without deciding this. Seven deliberate breaks each fail a case.

## Next actor

larry: the design note's open questions (section 11), before the ledger is built:

1. Later attempts in the background, or does the voice turn wait? The note recommends the background.
2. Three attempts, and the longest agent's time limit plus 60 seconds?
3. Unlisted tools count as changing something? This table assumes yes.
4. May a small model judge whether a result answers the request? Needed for 4C only.
