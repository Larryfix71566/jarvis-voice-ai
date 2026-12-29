---
date: 2026-12-29
system: claude
rows: [WS-07]
prs: [611]
---
# WS-07: the guard audit names the lines it can misread, and refuses unreadable inputs in one line

System: Claude Opus 5.6 (Claude Code cloud session). Session: https://claude.ai/code/session_01EHREEVHAfUsmvdehAUpsbL. Asked for by Larry on 2026-12-29: one independent item from Claude's rows, built locally first; Larry then approved the push and PR #611 into `next`.

- **Why.** The review-fixes log (`2026-12-08-ws-07-guard-audit-review-fixes.md`) left known limits in `scripts/voice_guard_audit.py`, the script Larry runs for the row's open reply-guard evidence box. Three are closed here. The row's Where line already gives Claude this script and its test for that box.
- **Change:**
  - A line that holds `reply_guard` more than once, or a carriage return before its end, is named by file and line in a `note:` under the reconciliation and in `check_by_hand` in `--json`. Before, a second record on such a line was not listed, and two opposite differences could cancel so that nothing was said. Such records are still not listed as events: line counts stay equal to `grep -c`.
  - A missing or unreadable database, or a folder given to `--db`, `--logs` or `--gaps`, prints one line on stderr and exits 2, with nothing on stdout. Before, each was a traceback.
  - A log or gaps file that does not exist is still skipped. Output for ordinary logs is unchanged, except the new empty `check_by_hand` list in `--json`.
- **Evidence** (Linux, Python 3.13.18, on `next` `ca5c4392`): `tests/unit/test_voice_guard_audit.py`, 55 passed; with the script from `next`, the 11 new cases fail and the 44 existing ones pass. `scripts/check_roadmap.py`: 0 errors, 0 warnings.
- **How the tests were run.** The project's packages are not installed in that container and nothing was installed. The file ran with `--noconftest` and import-only stand-ins for `openai` and `httpx`, kept outside the repository. The audit calls neither package.
- **Not done.** No normal run with `tests/conftest.py`, no full suite and no ruff before the PR was opened; its CI is the first full run. No real bot log or database was read. The fourth known limit (log calls the source re-read test cannot see) is unchanged.
- **Rollback.** Revert the commit.
- **Next.** larry: merge PR #611 if its checks are good. larry / claude: the Mac run and Larry's judgement of each `logged` event are still what the evidence box needs.
