---
date: 2026-12-30
system: claude
rows: [WS-33]
prs: [626]
---
# 2026-12-30: WS-33 early warning before the roadmap reader's limit, and a batch rule that keeps the room (Claude)

- **System:** Claude (Claude Code cloud session).
- **Go-ahead:** Larry, 2026-12-30: "Yes", to adding both an early warning and a rule that the daily batch archives older finished entries in the same pull request.

## Why

The reader's snapshot must stay under 1,048,576 bytes. #608 and #609 made room on 12-29. The next daily batch, #625, used 34,631 bytes of it: `main` went from 74,892 bytes left to 40,261. `next` holds more text, so another batch that size would put it over again once `main` is merged into it. Nothing warned before the limit.

## Change

- `scripts/check_roadmap.py` has a `size` check. It measures with the reader's own code and warns under 102,400 bytes left, naming the three largest rows. It is always a warning; `tests/unit/test_roadmap_reader.py` still enforces the limit. Without PyYAML it says it could not measure.
- The daily batch must leave the reader at least as much room as it found, by moving older finished entries word for word to `docs/roadmap-log/archive/` in the same PR (`ROADMAP.md` §0 rule 16, `AGENTS.md` item 6, `CLAUDE.md`). Open claims, scope locks, checklists, next steps and each row's newest entry never move.

## Evidence

- On this branch the check warns with about 39 KB left and exits 0.
- New tests: room above and below the threshold, over the limit, and the two cases where it cannot measure. The eight unit test files that read the roadmap or its reader: 278 passed.

## Remaining

- The warning is on from today and stays on until about 60 KB more is archived. This change archives nothing.
- **Next actor:** larry: merge. claude: the next daily batch follows the new rule.
