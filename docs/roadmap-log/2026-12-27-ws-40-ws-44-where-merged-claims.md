---
date: 2026-12-27
system: claude
rows: [WS-40, WS-44]
prs: [594]
---

# WS-40 and WS-44: Where lines name two merged claims by PR, not by branch

System: Claude. Session: https://claude.ai/code/session_01EHREETWBgj7BTTrttnsoog. Branch: `claude/roadmap-where-merged-claims-20261227` into `main`.

Larry, 2026-12-27, in this session: "Open Where-line PR". Both rows are Codex's; Larry's earlier message the same day: "You have my authorization to pick up any work."

## What was wrong

The roadmap drift check (`scripts/check_roadmap.py`, the `allowlist` job) fails a row that is still open when its Where line names a branch already merged into `main`. Two Where lines did:

- WS-44 named `codex/ws44-jarvis-efficiency-claim-20261224`, merged by #582 on 12-24.
- WS-40 named `codex/ws40-reconcile-claim-20261223`, merged by #579 on 12-24.

The job has failed on `main` on every commit since `6a7eae03` (12-23), and so on every pull request into `main`.

## What changed

`ROADMAP.md`, two Where lines, one sentence each:

- WS-44: "claim on `codex/ws44-jarvis-efficiency-claim-20261224` into `main`, implementation on `codex/ws44-jarvis-efficiency` into `next` after the claim merges (CX-46)" becomes "claim #582 on `main` (merged 12-24), implementation on `codex/ws44-jarvis-efficiency` into `next` (CX-46)".
- WS-40: "Register on `codex/ws40-reconcile-claim-20261223` into `main`. After registration, reconcile on `codex/ws40-reconcile-next-20261223` into `next`." becomes "Registered by claim #579 on `main` (merged 12-24). Reconcile on `codex/ws40-reconcile-next-20261223` into `next`."

No Owner, Scope, Status, Next step or Updated line changes. No ownership moves. The implementation branches stay named.

## What was run

- `python3 scripts/check_roadmap.py` with both claim branches fetched: 2 errors before (the two above, matching the hosted job), 0 errors and 0 warnings after.
- `git diff --check`: clean.

## Not covered

- Whether the implementation branches the two lines still name are in use. #583 and #584 merged `codex/ws44-jarvis-efficiency` into `next`, and #580 merged `codex/ws40-reconcile-next-20261223` into `next`. The check compares against `main`, so it does not flag them. Codex or Larry decides when those rows' Where lines change again.
- `validate` fails on `main` at `bf554e3b` for a different reason (the roadmap's size, fixed by #593). This change does not affect it.

## Next actor

larry: merge. It does not conflict with #593; either order works.
