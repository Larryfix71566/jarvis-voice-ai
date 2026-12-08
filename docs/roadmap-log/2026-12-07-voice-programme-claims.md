---
date: 2026-12-07
system: claude
rows: [WS-43, WS-39, WS-07]
prs: [465]
---
# Voice and conversation: three branches named in their rows

System: Claude Fable 5.2, in Larry's Claude session on 2026-12-07 ("complete work on - Voice and conversation from the roadmap, use sub-agents when possible"). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Change:** the `Where` field of WS-43, WS-39 and WS-07 names one new Claude branch each, with the files it may touch. Claude already owns all three rows; no owner, status, scope, checklist or §3 line changes. No new key, port, label or migration is reserved.
  - WS-43: `claude/ws43-midstream-failure-20261207`.
  - WS-39: `claude/ws39-tone-guardrails-20261207`.
  - WS-07: `claude/ws07-guard-audit-20261207`.
- **Why these three:** each closes a gap found by reading `next` at `76646189` against the row and ROADMAP §5.1, and each can be built and tested without the Mac. Each code PR carries its own log file with the evidence.
- **WS-44 is not touched here.** A first version of this PR also named a WS-44 branch for a bot-side guard against a speech-service reply with no audio. Another Claude session opened #464 for the same defect (fixed in the service) and #462 (the 12-07 daily batch, which edits WS-44's `Where` line) while this one was being prepared, so that branch was dropped before any code was pushed and WS-44's row is left exactly as `main` has it.
- **Not claimed:** turn-end option (b) (closure plan §10.4 row 2; §10.7 decision 3 is Larry's and the item F measurements are not in the repo), the per-voice field in `config/voices.yaml` (row 10; out of the row's Scope until row 11), removing the ElevenLabs code (row 11; gated on Larry accepting the local voice), local speech-to-text (row 15), `scripts/tts_ab.py` (Codex, claimed), and backlog F1 (no §2 row).
- **Evidence:** `python3 scripts/check_roadmap.py` on this branch: 0 errors, 0 warnings.
- **Next:** larry: merge. claude: open the three code PRs into `next`.
