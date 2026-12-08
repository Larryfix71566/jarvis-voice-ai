---
date: 2026-12-08
system: claude
rows: [WS-07]
prs: [488]
---
# WS-07: the guard audit's read-only database open could be defeated by the path

System: Claude Fable 5.2, the coordinating session of Larry's Claude session that began 2026-12-07, acting on an independent reviewer sub-agent's finding. Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Why.** The re-review of the audit script (merged as #471 and #481) found that `scripts/voice_guard_audit.py` built its SQLite URI from the unescaped path: `file:{db}?mode=ro`. A `#` in the path starts a URI fragment and swallows `?mode=ro`; a `?` in the path supplies its own query. The reviewer's runs: `--db 'a#b.db'` created an empty file `a`, and `--db 'new.db?mode=rwc&x'` created `new.db`. The default `data/jarvis.db` is affected the same way when the checkout path contains `#` or `?`. The script's "never modifies" statement rested on that open. The defect dates from `51b6c1e5`, before the review fixes.
- **Change.** The open is now `Path(db).resolve().as_uri() + "?mode=ro"`, which percent-escapes the path. Nothing else in the script changes.
- **Tests** (`tests/unit/test_voice_guard_audit.py`, 7 new cases): a database named with `#`, `?…&`, `%23` or a space is opened as that file and no other file appears beside it; a missing database with such a name raises and creates nothing; a write attempted on the audit's own connection is refused as read-only. On the old line 6 of the 7 fail (the space-in-name case passes on both); on this branch the file is 44 passed.
- **Evidence** (cloud container, Python 3.12.3, on `next` after #481): `pytest tests/unit/test_voice_guard_audit.py`: 44 passed; `ruff check --isolated --select F` on both files: all checks passed; `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings.
- **Also from the re-review, not changed.** Unknown `action=`/`kind=` words are still printed in the default tallies (documented, kept so default output stays byte-identical). The comment at lines 87-100 gives `jarvis/bot/pipeline.py` line numbers for commit `76646189`, which it names; on `next` those lines have moved. Behaviour against a WAL database in a directory the user cannot write was not checked: the container runs as root, so it needs a run on the Mac.
- **Next.** larry: nothing extra; the audit run already asked for (`.venv/bin/python scripts/voice_guard_audit.py --since 2026-09-25 --events`) is unaffected.
