---
date: 2026-12-29
system: claude
rows: [WS-33]
prs: [608, 609]
---
# 2026-12-29: WS-33 finished history moved out of ROADMAP.md, so the roadmap reader fits its limit again (Claude)

- **System:** Claude (Claude Code cloud session). Documentation only.
- **Go-ahead:** Larry, 2026-12-28: "Fix the roadmap size", answering whether to fix the failure on `next` in a separate pull request.

## Why

`tests/unit/test_roadmap_reader.py::test_real_repo_has_complete_card_count_and_bounded_snapshot` requires the roadmap reader's snapshot (every row, plus an index of the log files) to stay under 1,048,576 bytes. `next` at `ca5c439` measured 1,048,602, so `validate` failed there and on every pull request into it (first seen on #597). #602, #603 and #604 each passed alone and crossed the limit together.

Those three added the last few hundred bytes. Most of the growth was Claude's daily batch of 12-27: `4998a15a` added 75,206 bytes to `ROADMAP.md` and `218da335` took 22,964 back, 52,242 net.

## Change

30,973 bytes moved verbatim to [the second archive](archive/2026-12-29-roadmap-history.md), with a pointer left in each place:

- WS-17: Kimi's combined-main validation, revalidation and combined-source review claims, all three finished.
- WS-04: the 2026-11-06 merge validation with #290's merge record, and the design claim marked superseded.
- WS-23 and WS-24: the 2026-10-17 intake checkpoints marked preserved history.
- WS-34 and WS-35: the older entries in the middle of the Status line. The current state and the newest entries stay. A Status line counts more than once in the snapshot, so these save the most per byte.

Not moved: open claims, scope locks, checklists, row next steps, and any line that an open pull request (#596, #598, #599) edits. The limit is not raised: the Mac app enforces the same bound.

## Evidence

| Snapshot bytes (limit 1,048,576) | Before | After | Room left |
|---|---|---|---|
| `main` (`41f96e3`) | 1,011,917 | 953,922 | 94,654 |
| `next` (`ca5c439`) with this merged | 1,048,602 | 990,607 | 57,969 |
| the same, with #597 also merged | 1,048,943 | 990,948 | 57,628 |

- The merges with `next`, #596, #598 and #599 have no conflicts.
- The script that made the move asserts that each piece is found exactly once in the source, is in the archive, and is gone from `ROADMAP.md`.
- The set of row ids and every checkbox line are byte-identical before and after.
- `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings. On `next` with this and #597 merged: the eight unit test files that read the roadmap or its reader, 282 passed. The full unit suite is left to CI.

## Remaining

- The room left lasts as long as batches stay short. Another batch the size of 12-27's could use all of it. Nothing warns before the limit: the first sign is a red `validate`. A warning in `scripts/check_roadmap.py` would fix that; it is not in this change.
- **Next actor:** larry: merge the pull request into `next` (it unblocks the others), and the one into `main` (the same commit; `main` is the master copy).
