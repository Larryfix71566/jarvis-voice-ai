---
date: 2026-12-07
system: claude
rows: [WS-07]
prs: [471]
---
# WS-07: the guard audit lists events and separates them from startup-setting lines

System: Claude (sub-agent of Larry's Claude session, 2026-12-07). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws07-guard-audit-20261207`, cut from `next` at `76646189`. Files: `scripts/voice_guard_audit.py`, new `tests/unit/test_voice_guard_audit.py`, this log. Nothing else changed: not the detector, the database query, `jarvis/bot/voice_guidance.py` or any log format.

- **Change:** `scripts/voice_guard_audit.py` printed only a count per (action, kind). It now also has three flags. Without one, its output is byte-for-byte what it was.
  - `--events`: after the existing tallies, one line per guard event in file order: file name, line number, the timestamp at the start of the log line (`-` when the line has none), `action`, `kind` and `mode=` (the mode announced by the most recent startup-setting line before it in the same file; `mode=?` when there is none). Nothing else from the log line is printed.
  - `--reconcile` (also printed by `--events`): each startup-setting line with its timestamp and the mode it announced, then per-file and total counts of (a) guard event lines, (b) startup-setting lines, (c) `reply_guard_correction_deferred_inflight` lines, (d) any other line containing `reply_guard` (count and `file:line` only), their sum, the number of `reply_guard` lines dated before `--since`, and the grand total, which is what `grep -c reply_guard` counts over the same files. One sentence states that only (a) are guard events.
  - `--json`: the same facts as one JSON object and nothing else on stdout. It carries row ids, times, counts and the guard's own fields; it leaves out the stored sentences and gap texts that the default text output prints.
  - The three known formats are quoted in a comment with `path:line`. The old event pattern already matched every format the guard writes: six in `jarvis/bot/voice_guidance.py` (lines 226, 259, 262, 265, 268, 276) and three in `jarvis/agents/supervisor.py` (243, 246, 255). No pattern fix was needed. A test re-reads the source and fails if a `reply_guard` log format appears that the script would put in bucket (d).
  - Input handling was already several file paths (`--logs a b c`, default `logs/bot.launchd.log*` sorted by name, which puts the live log before `.1`, `.2`). That is unchanged and now pinned. The mode is tracked per file and is not carried from one file to the next.
  - The date filter is unchanged and pinned: a line that starts `YYYY-MM-DD` and is dated before `--since` is skipped; a line with no date at its start is always counted. A startup-setting line skipped this way still sets `mode=` for the events after it, and is shown once as "dated before --since; not counted".
- **Evidence** (Linux, shared virtualenv, Python 3.12.3; `NLTK_DATA=tests/fixtures/nltk_data` as in CI):
  - Before any edit, the script at `76646189` was run on a synthetic fixture (two logs, a four-row database, one gap record); its 13-line output (sha256 `b8efeaf9…331c3873`) is the expected text in `test_default_output_is_unchanged`. After the edit, `cmp` against that capture reported no difference.
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_voice_guard_audit.py tests/unit/test_voice_guidance.py -q -p no:cacheprovider`: 56 passed (24 of them in the new file).
  - `… -m pytest tests/unit/test_voice_workflows.py tests/unit/test_voice_workflow_eval_cases.py tests/unit/test_latency_probe.py -q -p no:cacheprovider`: 440 passed.
  - `/home/claude/venv/bin/python -m ruff check --isolated --select F scripts/voice_guard_audit.py tests/unit/test_voice_guard_audit.py` (ruff 0.16.1): All checks passed.
  - On the fixture, `--events` reported 5 events, 3 startup-setting lines, 1 deferred line, 1 other line (`a.log:11`), sum 10, 2 dated before `--since`, total 12; a count of fixture lines containing `reply_guard` is also 12.
  - `python3 scripts/check_roadmap.py`: 2 errors, 0 warnings, both `no front matter` on `docs/roadmap-log/2026-12-01-ws-45-phase1-diagnostics.md` and `2026-12-01-ws-45-stdio-adapter.md`. Both files are unchanged from `76646189` and belong to WS-45; this branch did not touch them. This log file adds no finding.
  - `pytest tests/unit -q` was started once and stopped by a 570-second limit before it printed a result, so there is no full-suite result from this session.
  - The script is not stdlib-only and never was: it imports `jarvis.voice_workflows` for the detector. Under this machine's system `python3` (3.13.18, no project packages) it stops at `ModuleNotFoundError: No module named 'openai'`, at an import line this change did not touch. It runs under the project virtualenv, which is what the plan's own command uses.
- **How to use it on the Mac** (repo root; reads `data/jarvis.db`, `logs/bot.launchd.log*` and `logs/capability_gaps.jsonl` by default, and writes nothing):

  ```bash
  .venv/bin/python scripts/voice_guard_audit.py --since 2026-09-25 --events
  ```

  Add `--json` in place of `--events` for a receipt.
  - "(a) guard event lines" is the number of genuine guard events. "(b) startup-setting lines" is the number of lines a plain grep also finds that are not events. The last total should equal `grep -c reply_guard` summed over the same files.
  - The event list gives each event's time, action, kind and the mode in force. In `log` mode, `action=logged` is a sentence the guard would have stopped in `correct` mode; `exempt` and `exempt_explicit_ask` are sentences the detector matched and the guard lets through in every mode.
  - Precision is the share of `action=logged` events whose sentence Larry judges to be a real refusal or hand-off; the rest are the false refusals a switch to `correct` would have produced. The sentences are in the first section ("#id time kind: sentence", first 25 rows; `--json` lists every row id). Match an event to its row by time: `--since` is UTC for the database, per the script's help; the bot log's stamps are logging's `asctime` (`jarvis/logging_config.py:7`), which `jarvis/status/logs.py:53` describes as local wall-clock time.
  - `scripts/mortimer.sh` keeps five rotated generations of each log, so events in older logs are gone; the database section still covers the whole period.
- **Not done:** no real log or database was read; every number above comes from synthetic fixtures. Precision still needs Larry's judgement of each event's sentence. The guard mode was not changed and no switch is proposed here. The event list cannot show the sentence, because the guard does not log it.
- **Next:** larry / claude: run the command above on the Mac and record the counts, the event list and Larry's judgement of each `logged` event in a WS-07 receipt; the guard-mode decision stays with Larry.
