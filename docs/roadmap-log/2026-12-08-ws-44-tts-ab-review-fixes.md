---
date: 2026-12-08
system: claude
rows: [WS-44]
prs: [489]
---
# WS-44: `scripts/tts_ab.py` review fixes (follow-up to #476)

System: Claude (sub-agent of Larry's Claude session, 2026-12-08). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws44-tts-ab-review-fixes-20261208`, cut from `origin/next` at `bb93c3ac`. Not pushed; no PR yet.

An independent reviewer returned CHANGES REQUESTED on `scripts/tts_ab.py` after #476 had already merged into `next`. This change answers every finding. Files: `scripts/tts_ab.py` (1155 lines), `tests/unit/test_tts_ab.py` (1562 lines) and this log.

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
  - Warm-up: the service has `POST /warm` with body `{"voice"}`; each service voice is warmed first and any error from it is ignored. The service's "not ready" answer is 503 with JSON `{"ok": false, "error", "state"}`. A 503 whose `state` is `loading`, `cold` or `busy` is retried every 2 s until `--warm-seconds` (default 120) is used up for that request, then the run stops as before. Any other 503 is not retried.
  - `metrics.json` must be UTF-8 and valid JSON or the run is refused before it starts; its text is still stored and printed as supplied.

- **Decisions for Larry to check:**
  1. **Folder clips are no longer byte-for-byte copies.** The coordinator decided this on Larry's behalf (finding F2): embedded tags can name the source in a player and defeat the blind, so the samples are kept bit for bit and the tags are dropped. This reverses "copied byte-for-byte" in the first version.
  2. A cloning candidate that writes 32-bit float WAV is now refused and must be converted to 16- or 24-bit PCM first. Before, whether it was accepted depended on the Python version.
  3. `--out`'s parent folder must exist (`mkdir -p ~/tts_ab` before the Mac check's first run).
  4. `busy` and `cold` are retried as well as `loading`. `busy` is what the service answers while another designed-voice request is still running.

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

- **Next:** Larry: push the branch and open the PR into `next`; check the four decisions above; run the Mac check. Claude (rows 9 and 10): produce the candidates' WAVs as 16- or 24-bit PCM. Claude's daily batch folds this log after merge.
