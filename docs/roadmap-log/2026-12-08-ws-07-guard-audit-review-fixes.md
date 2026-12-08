---
date: 2026-12-08
system: claude
rows: [WS-07]
prs: [481]
---
# WS-07: the guard audit's review fixes, which #471 merged without

System: Claude (the fixes were written by the sub-agent that wrote #471 and re-reviewed by the independent reviewer sub-agent, both in Larry's Claude session that began 2026-12-07; the coordinating session, Claude Fable 5.2, verified and opened this PR). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Why this PR exists.** #471 was opened as a draft while an independent review was running. The review asked for changes; the fix commit `497dabee` was committed at 03:01 UTC on 2026-12-08. #471 had been merged at 02:52 UTC, at `faa77932`, so `next` got the first version without the fixes. This PR is that one commit, cherry-picked onto `next` at `c89bb61b`, minus its edits to the merged log file `2026-12-07-ws-07-guard-audit-events.md` (a PR does not edit another PR's log file).
- **Two statements in the merged log file are wrong for the code now on `next`,** and this PR is what makes them true or corrects them:
  - "the sum matches `grep -c reply_guard`" fails on a log that contains a bare carriage return inside a line: on the reviewer's four-line log grep counted 3 lines and the script counted 4, and an event on line 3 was reported as line 5. Fixed here: the listing and reconciliation read lines split on `\n` only.
  - "writes nothing" is not accurate for the bot's database, which is in WAL mode: opening it read-only can leave `-shm` and `-wal` files beside it. The database, logs and gaps file are never modified. The wording is corrected in the script's docstring and `--help`, and the read-only test now uses a WAL database.
- **Other changes in the commit** (`scripts/voice_guard_audit.py`, `tests/unit/test_voice_guard_audit.py`):
  - Only known values are echoed in `--events`, `--reconcile` and `--json` (the six real action names, the reply kinds, the guard modes, true/false); a line with any other word is counted under "other" with file and line only. The timestamp is ASCII digits, at most 26 characters.
  - Every before-`--since` startup line that a listed event takes its mode from is printed; the "in force when the counted lines begin" label is gone. The startup block's header count matches its rows.
  - An event whose action the guard cannot write under the announced mode is flagged ` !mode` with one explanatory line (`mode_conflict` in JSON).
  - `--help` carries the privacy, reconciliation and side-file notes.
  - The default output is unchanged. The default tallies keep the old line reading on purpose so that output stays byte-identical; when they differ from the listing, the reconciliation prints a `note:` line.
  - JSON shape: per-file `mode_before_since` became the list `announcements_before_since`; events gain `mode_conflict`; the reconciliation gains `mode_conflicts`, `default_tally_total` and `default_tallies_match_events`.
- **Evidence** (cloud container, Python 3.12.3, on this branch at `next` `c89bb61b` plus the commit, run by the coordinating session):
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_voice_guard_audit.py tests/unit/test_voice_guidance.py -q -p no:cacheprovider`: 69 passed (37 in the audit file; 56 and 24 before).
  - `ruff check --isolated --select F` on both files: all checks passed. `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings.
  - The independent re-review of `497dabee` (APPROVE WITH NITS): its own reproductions of the findings all came back fixed; the default output was identical to the script at `76646189` on seven argument sets and six further logs; 4,500 randomised logs mixing `\n`, `\r` and `\r\n` gave 0 mismatches for the default tallies against the old script, and every listed line number was a grep line number.
- **Known limits, from the re-review, not changed:**
  - Two full records on one `\n`-line separated by a bare `\r`: only the first is listed. The `note:` line fires; treat any note as "go look at the log".
  - The note compares tally totals, so opposite differences can cancel (needs a `\r`-separated piece carrying its own earlier date).
  - The source re-read test does not see `logger.log(level, fmt)`, a format held in a constant, or `print()`; pipecat can log the task name `reply_guard_correction` at error and warning level as well as trace. Such lines land under "other".
  - A directory given as a log path, or a missing database, still ends in a traceback, as before.
- **Not done.** No real bot log or database was read. Full `pytest tests/unit` was not run on this branch (CI on the PR is the first full run).
- **Rollback.** Revert this PR; the audit returns to #471's version.
- **Next.** larry: merge, then run `.venv/bin/python scripts/voice_guard_audit.py --since 2026-09-25 --events` on the Mac for the reply-guard evidence box.
