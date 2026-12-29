---
date: 2026-12-29
system: claude
rows: [WS-07]
prs: [611]
---
# WS-07: the guard audit prints a whole report or one error line

System: Claude Opus 5.6 (Claude Code cloud session). Session: https://claude.ai/code/session_01EHREEVHAfUsmvdehAUpsbL. Asked for by Larry on 2026-12-29, after two scratch reviews by Codex. Codex reviewed the revision before this one, not this one.

- **Why.** The first change in PR #611 refused logs passed as a pipe, which `next` accepts, and left tracebacks for unreadable logs and gaps files and for malformed gaps lines. Codex also showed reports that were cut short but exited 0, and a run that waited for ever on a pipe put in the database's place.
- **Change** (`scripts/voice_guard_audit.py` and its test):
  - Every input is read before anything is printed. A failure at any point is one line on stderr, nothing on stdout, exit 2.
  - A file that disappears or is replaced before it is opened, or ends before the size it had at the start, is an error. A log may grow, and may be renamed once it is open.
  - Opening the database has a 30 second limit. A pipe put in a log's place is not waited for. `--logs` and `--gaps` take pipes and `/dev/stdin`; a pipe named twice is refused.
  - Gaps lines that are not a JSON object, records without a valid `ts`, and latencies of more than seven digits are left out and reported. A stored reply that is not text, and a `--since` that is not a date, are errors.
  - `--json` adds `capability_gaps_skipped` and, with `--turn-lines-after`, `first_audio.left_out`. Records with a bad `ts` used to be counted, so a file that holds any now shows a lower count.
- **Evidence** (Linux, synthetic inputs only): the script's test file, 250 passed as a non-root user on Python 3.12.3 and 3.13.18, and on 3.13.18 merged with `next` `f2df1002`.
- **How the tests were run.** With `--noconftest` and import-only stand-ins for `openai` and `httpx`, because the project's packages are not installed in that container.
- **Not done.** No full suite or CI on this change when this was written. No Mac, real log or real database. A file cut short and then refilled past its old size is not noticed, and a log or gaps pipe whose writer never closes it is waited for.
- **Rollback.** Revert the commit.
- **Next.** larry / claude: the Mac run and Larry's judgement of each `logged` event are still what the evidence box needs.
