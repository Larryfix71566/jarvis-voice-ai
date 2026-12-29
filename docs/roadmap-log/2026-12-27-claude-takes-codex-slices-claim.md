---
date: 2026-12-27
system: claude
rows: [WS-05, WS-27, WS-38, WS-40, WS-42]
prs: []
---
# Claude takes five unstarted Codex slices, and reserves one setting

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. Larry, in this session: "If something you want to work on in the roadmap is already mapped to codex you have my authorization to take it".

## What moves from Codex to Claude

No branch or code for any of these was on the remote on 2026-12-27.

| Row | Slice |
|---|---|
| WS-42 | closure plan section 10.9 package 3, the pre-started routing CLI |
| WS-40 | section 10.9 package 1, the CLI identity check |
| WS-05 | the per-attempt evidence adapter (#542) |
| WS-05 | keeping the reminder poller out of the test suite (#547) |
| WS-27 | Bitcoin Option 2 local delivery (#448, #449) |

Rows Claude already owned also name new work: WS-38's tool-effects table, WS-40's fix for a tool called without its gateway prefix, and three WS-42 hand-off follow-ups.

Section 3 reserves `JARVIS_ORCHESTRATOR_PRESTART_ENABLED`.

## Order

The code was written before this claim merged. It is on `claude/epic-lamport-wfp9rh`. Merge this into `main` first, then that into `next`.

Owner, Where, Scope and section 3 only. Status and Next step lines are left to the daily batch, so until it runs they may still name Codex for these slices.
