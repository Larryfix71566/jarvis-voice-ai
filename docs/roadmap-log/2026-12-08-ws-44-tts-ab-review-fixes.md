---
date: 2026-12-08
system: claude
rows: [WS-44]
prs: [489]
---
# WS-44: `scripts/tts_ab.py` review fixes (follow-up to #476)

System: Claude (sub-agent of Larry's Claude session, 2026-12-08). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws44-tts-ab-review-fixes-20261208`, cut from `origin/next` at `bb93c3ac`. It is PR #489 into `next`. The first commit (`a89b0484`) answered the review; a second commit answers the re-review (see the section at the end).

An independent reviewer returned CHANGES REQUESTED on `scripts/tts_ab.py` after #476 had already merged into `next`. This change answers every finding. Files: `scripts/tts_ab.py` (1155 lines at the first commit, 1245 after the re-review), `tests/unit/test_tts_ab.py` (1562, then 1803) and this log.

- **Order of work:** the new and changed tests were written first and run against the merged script: `74 failed, 75 passed`. After the script was changed: `149 passed`. Four of the reviewer's "unpinned" behaviours (redirects, odd byte count, a BOM on the `file` column, the listening order) already worked, so their new tests passed against the merged script; whether they now bite is shown by the breakage run under Evidence.

- **F1, the output folder:**
  - A run is collected in memory, written into a fresh private folder made with `tempfile.mkdtemp(dir=<parent of --out>, prefix=".tts_ab-")`, `key.json` last, and moved into place with one `os.rename`.
  - If `--out` exists at that moment it must still be an empty real folder: it is checked again, removed with `os.rmdir` (which fails if it is no longer empty) and then replaced. If either step fails, the run exits 2 saying the folder changed during the run, and only the staging folder is removed.
  - On any failure or interrupt only the staging folder is removed. A pre-existing empty `--out` stays in place. Ctrl-C exits 130 with one line.
  - A symlinked `--out` (dangling or not) is refused up front, exit 2.
  - Chosen: an `--out` whose parent folder does not exist is refused, not created, so a failed run never leaves a folder it made.
  - Beyond the request: a pre-existing empty `--out` keeps its permissions; a new one gets ordinary permissions, not the staging folder's 0700. A write error (disk full and the like) is now exit 1 with one line, not a traceback.
- **F2, folder clips:** the script reads the RIFF container itself, keeps the `fmt ` and `data` chunk bytes as they are, and writes a file holding only `RIFF/WAVE`, `fmt ` and `data`. Every other chunk is dropped. `key.json` records, per folder clip, `original_sha256` (the file as supplied) and `audio_sha256` (its `data` bytes). Beyond the request: `--reveal` re-reads each folder clip, compares its audio with `audio_sha256` and prints how many still match. README.txt says what was kept and dropped, and that sample rate, bit depth, channels and loudness can differ by source.
- **F5, which WAVs are accepted:** PCM (format tag 1) and `WAVE_FORMAT_EXTENSIBLE` with a PCM sub-format. Refused before the run, naming the source and file: floating-point (tag 3 or extensible float), compressed or unknown formats, RF64/BW64, RIFX, a chunk that runs past the end of the file, no `fmt ` or `data` chunk, more than one of either, an inconsistent header, and less than one frame of audio. Python's `wave` module no longer reads folder clips.
- **F3, `scores.csv` encoding:** read as UTF-8 with or without a BOM; as UTF-16 only when it starts with a UTF-16 BOM; anything else (Latin-1 bytes, UTF-16 without a BOM, UTF-32, text holding NUL) is refused with exit 2 and "save as CSV UTF-8". Nothing is printed to stdout on a refusal.
- **F4, pinned behaviours:** tests now cover a redirect not being followed (a second listener gets 0 requests), an odd byte count, a truncated body by both Content-Length and chunked encoding (the message says truncated), the idle timeout on a silent server, a BOM on the `file` column, and the per-sentence listening order being shuffled.
- **Smaller fixes, each one line and exit 2 unless noted:**
  - `--service-url`: an unparsable URL or port is refused, and a URL with a user name or password is refused without being echoed.
  - `natural_key` compares any two names; digit runs are ASCII only.
  - Scores accept ASCII digits only (`3.٥` is refused).
  - `key.json` is checked for shape before use (20 hand-edit cases tested, including zero sentences).
  - The `scores.csv` header may say `filename` instead of `file`; with both, `file` is read.
  - Response type: `services/mortimer-speech/mortimer_speech.py` sends `Content-Type: application/octet-stream` on a good `/synthesize` and `application/json` on errors. A 200 whose Content-Type is present and is not `application/octet-stream` is now a failure; a 200 with no Content-Type is accepted.
  - `--timeout` is documented as an idle limit (connecting, waiting for the first audio, between two pieces). New `--max-seconds` (default 600) bounds the whole request and is checked each time audio arrives, so a request can run up to `--max-seconds` plus one `--timeout`.
  - Comment lines in `--sentences` are still skipped, and the summary now says how many. A sentences file that is not UTF-8 is refused (not asked for; same rule).
  - Warm-up: the service has `POST /warm` with body `{"voice"}`; each service voice is warmed first and any error from it is ignored. The service's "not ready" answer is 503 with JSON `{"ok": false, "error", "state"}`. A 503 whose `state` is `loading`, `cold` or `busy` is retried (the real service never sends `cold` in a 503; see the re-review section) every 2 s until `--warm-seconds` (default 120) is used up for that request, then the run stops as before. Any other 503 is not retried.
  - `metrics.json` must be UTF-8 and valid JSON or the run is refused before it starts; its text is still stored and printed as supplied.

- **Decisions for Larry to check:**
  1. **Folder clips are no longer byte-for-byte copies.** The coordinator decided this on Larry's behalf (finding F2): embedded tags can name the source in a player and defeat the blind, so the samples are kept bit for bit and the tags are dropped. This reverses "copied byte-for-byte" in the first version.
  2. A cloning candidate that writes 32-bit float WAV is now refused and must be converted to 16- or 24-bit PCM first. Before, whether it was accepted depended on the Python version.
  3. `--out`'s parent folder must exist (`mkdir -p ~/tts_ab` before the Mac check's first run).
  4. `busy` is retried as well as `loading`. `busy` is what the service answers while another designed-voice request is still running. `cold` is in the retry set too but the real service never sends it in a 503: its `warm()` turns a cold or failed voice into `loading` before answering (`mortimer_speech.py:280-293`). My earlier wording here implied it could arrive; it cannot.

- **Evidence** (Linux sandbox, from the worktree root):
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_tts_ab.py -q -p no:cacheprovider`: `149 passed` (Python 3.12.3; 75 test functions).
  - Breakage run: 43 one-line breakages of the script, each run against the suite and the script restored after each (`cmp` against the saved copy was clean). All 43 made a test fail; 0 survived. They include each behaviour the reviewer found unpinned.
  - `/home/claude/venv/bin/python -m ruff check --isolated --select F scripts/tts_ab.py tests/unit/test_tts_ab.py`: `All checks passed!`
  - `python3 -I scripts/tts_ab.py --help` under system Python 3.13.18 and `/usr/bin/python3.11`: exit 0.
  - `python3 scripts/check_roadmap.py`: see the last line of this section.
  - Hand run in `/tmp/tts_ab_fix_dryrun.t70MO7`, outside the repo. Source `tagged`: 8 WAVs with a `LIST/INFO` chunk (title, artist, encoder), half before `data` and half after with a `bext` chunk too, plus an invented `metrics.json`. Source `clean`: 8 plain WAVs. All audio was constant-value samples, not speech.
    - All 8 tagged inputs contained the tag text. After `--out … --seed 20261208 --source tagged=folder:… --source clean=folder:…` (exit 0, `Clips: 16`), a search of every output clip, `sheet.csv` and `README.txt` for the tag text, `LIST` and `bext` found 0 files.
    - Example key entry: `a2.wav` → `{"sentence": 4, "source": "tagged", "original_file": "take_4.wav", "original_sha256": "8c473c2a…86f2", "audio_sha256": "2738a6b7…29ba"}`; the original was 5004 bytes and the written clip 4844. A separate script confirmed for 16 of 16 clips that both hashes match the original file and the written audio.
    - The same run under Python 3.11, 3.12 and 3.13 wrote identical clips. A source of 32-bit float WAVs was refused under all three: `source 'floaty': take_1.wav holds floating-point samples. Convert it to 16- or 24-bit PCM WAV.`, exit 2.
    - `--reveal` with a `filename,score` header exited 0: means `tagged 2.750`, `clean 3.375`; `tagged 1, clean 4, ties 3`; the `metrics.json` text as supplied; `16 of 16 clips still hold the audio recorded in key.json`.
  - `python3 scripts/check_roadmap.py` with this log in place: `roadmap check: 0 errors, 0 warnings`.

- **Not tested:**
  - The real speech service, real voices, `/warm` and a real 503 from a loading voice: all service tests use the fake. The service's routes, headers and 503 body were read from its source, not observed.
  - The Mac, macOS's own Python 3.9, and an actual listening session. In this session the lowest interpreter run was 3.11; both files parse with `ast.parse(..., feature_version=(3, 9))`. The reviewer reports running the first version under CPython 3.9.25 on Linux; this version was not rerun there.
  - The rename-over-a-reappeared-folder race is tested by making `os.rename` fail, not by a real race.
  - The full `pytest tests/unit` suite was not run; only this file.

- **Known limits:**
  - Scoring with dummy values, revealing, then re-scoring cannot be detected. This is inherent: the listener holds the key.
  - How Finder, QuickTime or Music display tags was not tested. It no longer matters for folder clips, which carry none.
  - What the real cloning candidates write (format, tags, float or PCM) is untested.
  - macOS's own Python 3.9 was not run (see above).
  - A streamed WAV whose sizes were never filled in (for example written to a pipe) is refused as truncated and must be exported again.

- **Corrections to the merged log** (`2026-12-07-ws-44-tts-ab.md`, not edited here because a PR does not edit another PR's log):
  - "No PR is open yet": it was #476, merged 2026-12-08 03:24 UTC.
  - "cut from `next` at `76646189`": the branch was rebased to `30ba5f81` before the PR.
  - "`check_roadmap.py`: 2 errors": 0 errors after the rebase.
  - The reassignment to Claude that it mentions is on `main` since #474 merged (2026-12-08 03:23 UTC).
  - Its "copied byte for byte" and "`--reveal` refuses … then prints …" descriptions are superseded by this log where they differ: folder clips are rewritten without tags, a failed run no longer removes a pre-existing empty `--out`, and `metrics.json` must be valid UTF-8 JSON.
  - Its Mac check still stands with two changes: run `mkdir -p ~/tts_ab` first, and the reference-clip folder must hold PCM WAVs.

- **Next:** Larry: merge #489 at his discretion; check the decisions above and in the re-review section; run the Mac check. Claude (rows 9 and 10): produce the candidates' WAVs as 16- or 24-bit PCM. Claude's daily batch folds this log after merge.

## Re-review of #489 (APPROVE WITH NITS) and the second commit

The independent re-review of `a89b0484` approved with nits. The second commit fixes them. Tests were written first and run against the branch tip `b9e4f976`: `26 failed, 156 passed, 1 skipped`. After the change: `182 passed, 1 skipped` (89 test functions; the skipped test needs a non-root user and was run by hand, below).

- **L1:** `--timeout`, `--max-seconds` and `--warm-seconds` must be finite and at most 86400 s. `inf`, `1e400`, `-inf`, `nan` and `1e12` are refused in one line, exit 2, before any request.
- **L2:** SIGTERM and SIGHUP (a closed Terminal window) now clean up as Ctrl-C does and exit 143 and 129. Tested with a real signal sent to a subprocess that is stopped in the middle of writing the staging folder: afterwards the folder holds neither a staging folder nor `--out`. The previous handlers are put back when `main` returns.
- **L3:** `check_out` now creates and removes a probe folder beside `--out` before anything else is read or requested. An unwritable parent is exit 2, one line, with 0 requests to the service.
- **L4:** an `--out` that is the current folder, or one above it, is refused: "Name a folder you are not standing in." The wording "never removes a folder it did not create" was wrong for an existing empty `--out` and is gone from the docstring and `--help`. They now say: an existing empty `--out` is replaced by the finished run (the empty folder is removed and the run takes its name and permissions); a failed or interrupted run removes only its own private folder and leaves an existing empty `--out` as it is. The same correction applies to the F1 bullets above, which describe the mechanism correctly but call it "replaced" only in passing.
- **L5:** the `fmt ` chunk is no longer copied. It is written afresh from the fields read: 16 bytes for plain PCM, 40 bytes for extensible PCM with cbSize 22 (valid bits and channel mask kept). Bytes after the standard fields, and a nonsense byte-rate field, no longer reach a clip. An extensible chunk shorter than 40 bytes is refused. `audio_sha256` is still over the `data` bytes, which are untouched. This supersedes "keeps the `fmt ` … chunk bytes as they are" under F2 above.
- **L6:** stdout and stderr are set to `errors="backslashreplace"` at the start, so text the terminal cannot encode is printed escaped. Tested in a subprocess with `PYTHONIOENCODING=ascii:strict`.
- **N2:** when the wait for a loading voice runs out, the script does one `GET /health` and, if the `designed` map shows a state starting with `failed` for that voice, adds it to the one-line error. The retry set is unchanged. The statement about `cold` is corrected above.
- **N3:** a chunk id is printed with unprintable bytes escaped.
- **N4:** a `--service-url` with a query or a fragment is refused, exit 2, without being echoed.
- **N7:** a file the CSV reader rejects (for example an oversized field) gets its own message, not "not UTF-8".
- **N8:** whitespace and newlines in any text that came from the server are collapsed, so a service failure is always one line.
- **N9:** `--reveal` exits 1, after printing the results, when a folder clip is missing or its audio no longer matches `key.json`. `--help` says so.
- **N10:** the two stale lines about pushing and opening the PR are corrected above.

- **Decisions for Larry to check, added by the re-review:**
  5. `--reveal` exits 1 when a folder clip no longer matches its recorded audio (it still prints the results).
  6. `--out` may not be the folder you are standing in, or one above it.
  7. Time limits above 86400 s are refused.

- **Evidence for the second commit** (Linux sandbox, from the worktree root):
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_tts_ab.py -q -p no:cacheprovider`: `182 passed, 1 skipped`.
  - 14 one-line breakages, one per fix: 13 made a test fail. The 14th (handlers not put back) survived because an earlier test in the same run had already left the handler installed; the test was rewritten to install its own handler first, and then failed against that breakage (`1 failed`).
  - `ruff check --isolated --select F` on both files: `All checks passed!`
  - `--help` with `-I`: exit 0 under `/usr/bin/python3.11` (3.11.18), `/usr/bin/python3.12` (3.12.3) and `python3` (3.13.18).
  - `python3 scripts/check_roadmap.py`: `roadmap check: 0 errors, 0 warnings`.
  - By hand as a non-root user (`setpriv --reuid 65534`), `--out` under a folder with mode 555: `cannot create a folder in '…/locked', where the run is built … Choose an --out in a folder you can write to.`, exit 2, folder left empty. This is the case the skipped test covers.
  - By hand, `--out .` from inside an empty folder: refused, exit 2; the folder still exists and is still the shell's folder.

- **Known limits, left as they are on the re-reviewer's advice:**
  - `/warm` has no overall time bound, only the idle limit. The real `/warm` returns one small JSON body.
  - A 200 that has neither Content-Length nor chunked encoding cannot be told from one that was cut short.
  - A WAV-format body from the service would be wrapped as if it were raw PCM. The real service sends raw PCM.
  - Volumes where `chmod` fails (some network or FAT volumes) are untested; a failure there stops the run with exit 1 and leaves nothing behind.
  - With `--seed N`, anyone who knows N and the source order can rebuild the mapping. Leave `--seed` off for a real blind run.
  - SIGKILL and a power loss cannot be cleaned up after; a `.tts_ab-*` folder left that way is safe to delete.

- **Not tested in the second commit:** the real service's `/health` answer (its shape was read from the source: `designed` is a map of voice to state); macOS signals and a real closed Terminal window; Python 3.9 and 3.10.
