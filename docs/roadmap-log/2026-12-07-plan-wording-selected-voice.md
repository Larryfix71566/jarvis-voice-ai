---
date: 2026-12-07
system: claude
rows: [WS-27, WS-13]
prs: [463]
---
# Plans: "selected" local voice, not "accepted"

System: Claude (session configured for `claude-fable-5-2`), in Larry's Claude session. After #461 merged, a review found three plan lines calling the local voice "accepted"; Larry asked for the issues to be corrected.

- **Change:** three words, documentation only. In the enhancement plan §3.2.1 (two lines) and the mail, calendar and brief plan §R.0g.1 (one line), "accepted local voice / TTS" becomes "selected local voice / TTS".
- **Why:** `accepted` is a row status in `ROADMAP.md` §0 (Mac or live acceptance done). The WS-44 row records no acceptance of any voice, and §5.1 itself says "current selected local Jarvis-style voice". The plans now use the same word.
- **Not changed:** no requirement, gate, owner, scope, status line or checkbox. The text was written by Codex in #461; this edits only those three words.
- **Checked:** `python3 scripts/check_roadmap.py` reports 0 errors and 0 warnings; `git diff --check` is clean. No runtime test applies.
- **Left / next actor:** larry: merge at his discretion.
