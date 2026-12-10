---
date: 2026-12-09
system: claude
rows: [WS-44]
prs: [504]
---
# WS-44: `scripts/tts_ab.py`: signals, the `/health` reason, and smaller review points

System: Claude (sub-agent of Larry's Claude session, 2026-12-09). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws44-tts-ab-signal-health-20261209`, cut from `origin/next` at `36499811`. Not pushed; no PR yet. Files: `scripts/tts_ab.py` (1312 lines), `tests/unit/test_tts_ab.py` (2004 lines) and this log.

PR #489 merged into `next` before the review of its second commit (`7ff1fdf4`) was acted on. That review asked for changes; this is the follow-up. The tests were written first and run against `origin/next`: `9 failed, 184 passed, 1 skipped`. After the change: `193 passed, 1 skipped` (99 test functions; the skipped test needs a non-root user).

- **M1, the reason a voice failed to load:** the real service restarts a failed load on every `/synthesize` and then reads `loading` (`mortimer_speech.py:280-292`), so asking `/health` straight after the last 503 almost never showed the reason. The script now asks `/health` before each retry (after the wait, before sending `/synthesize` again), remembers the last `failed…` state seen for the voice, and puts it in the final error. The test's fake service now behaves like the real one for designed voices: a request for a cold or failed voice sets it to `loading` and the load fails again 0.05 s later. Against the old code that test read no reason.
- **M2, `nohup`:** a signal whose disposition is "ignore" when the script starts is left ignored. Handlers are now installed only where the default action is in place, so a handler set by a caller is also left alone. Tested with a subprocess started with SIGHUP ignored: it survives SIGHUP and then exits 143 on SIGTERM with nothing left behind.
- **L1, several signals:** the handler now sets SIGINT, SIGTERM and SIGHUP to "ignore" before it raises, and `main` puts the old handlers back after clean-up. SIGINT goes through the same handler. Tested with real signals to a subprocess whose clean-up is slowed by 1.5 s: three more signals arrive during it, the staging folder is still removed, exit 143 (or 130 when Ctrl-C came first).
- **Smaller points:**
  - The writable-parent probe moved out of `check_out` to after the argument checks (sentences file, source folders, WAV counts and formats) and still before any request. The three signals are held back with `pthread_sigmask` for the probe's create-and-remove, so the probe folder cannot be left behind.
  - A previous handler reported as `None` (installed from C) is not restored.
  - The error modes of `sys.stdout` and `sys.stderr` are put back when `main` returns.
  - Control characters (ESC, BEL, C1 codes and the like) in text that came from the server are printed escaped (`\x1b`).
  - `--out` is checked against the current folder before it is checked for emptiness, so an `--out` above the current folder is refused as such, not merely as "not empty".
  - New tests pin the extensible `wValidBitsPerSample` and `dwChannelMask` being kept, and the "or one above it" half of the `--out` check.
  - The comment that said nothing odd survives inside the fmt fields now says what is true: the fields are carried over as read, not validated, and the byte rate is recomputed.

- **Evidence** (Linux sandbox, from the worktree root):
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_tts_ab.py -q -p no:cacheprovider`: `193 passed, 1 skipped` (Python 3.12.3).
  - The same file under `/usr/bin/python3.13` and `/usr/local/bin/python3.13` (3.13.18) and `/usr/bin/python3.11` (3.11.18): `193 passed, 1 skipped` each. Python 3.11 has no pytest of its own; it ran the venv's pytest through `PYTHONPATH` with `--noconftest -c /dev/null`, so the repo's conftest was not loaded there.
  - 11 one-line breakages, one or more per fix: all 11 made a test fail.
  - `ruff check --isolated --select F` on both files: `All checks passed!`
  - `--help` with `-I`: exit 0 under 3.11, 3.12 and 3.13.
  - `python3 scripts/check_roadmap.py`: `roadmap check: 0 errors, 0 warnings`.
  - By hand: `nohup python3 -I scripts/tts_ab.py --out … --source a=folder:… --source b=folder:…` exited 0 and wrote 16 clips.

- **Not tested:**
  - The real speech service. M1 is tested against a fake written to match the service's source; the reviewer's run with the real app has not been repeated here.
  - macOS: signals, a closed Terminal window, `nohup`, and `pthread_sigmask` there.
  - Python 3.9 and 3.10 (not installed here; both files parse with `feature_version=(3, 9)`).
  - The probe's signal hold is not tested by a race, only by reading: the mask is set before `mkdtemp` and lifted after `rmdir`.

- **Known and unchanged:**
  - `--timeout 1e-320` is accepted (any positive number up to 86400 is).
  - On a case-insensitive volume, `--out ~/X/Empty` from the folder `~/x/empty` might get past the current-folder check, which compares resolved paths as text. Untested; it needs the Mac.
  - `--reveal` does not notice a missing or altered clip that came from the speech service: only folder clips have a recorded hash.
  - A signal that arrives while `main` is putting the old handlers back is ignored, not acted on.

- **Next:** Larry: push the branch and open the PR into `next`; run the Mac check from the first log, with `nohup` and a closed Terminal window as two extra cases. Claude's daily batch folds this log after merge.
