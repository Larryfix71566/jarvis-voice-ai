---
date: 2026-12-01
system: claude
rows: [WS-40, WS-42, WS-44, WS-39, WS-41]
prs: [445, 446]
---
# Four packages of the enhancement program go to Codex; the rows that lived only on `next` come to `main`

System: Claude Fable 5.2, in Larry's Claude session. Larry, 2026-12-01 03:29 UTC: "update the repo so that codex can handle some of the enhancement work too".

- **What blocked Codex before this:**
  - `AGENTS.md` tells Codex to find its row in `ROADMAP.md` on `origin/main`. Rows WS-39 to WS-42 and five §3 reservation paragraphs existed only on `next`, so two of the program's rows could not be found there. `scripts/check_roadmap.py` on `main` (`29fea55`) warned "WS-40: mentioned but not defined as a block" and the same for WS-42.
  - Every row of closure plan §10.4 named Claude as owner.
- **Change:**
  - `ROADMAP.md`: the four rows and the five reservation paragraphs are copied from `next` (`ddffee8`) unchanged; before the copy, `next`'s file was `main`'s plus exactly those lines. Then Owner, Where and Scope in WS-40, WS-42 and WS-44 name Codex for four packages, and §4 gains CX-31.
  - Closure plan: new §10.9 with the four packages, their files, what must stay true, the tests and the Mac check for each; a pointer under the §10.4 table; one header line.
  - `AGENTS.md`: one bullet, that enhancement work is claimed on `main` and lands on `next`, pointing at §10.9.
- **The packages:** 1, cache the CLI identity check (WS-40, §10.4 row 4); 2, a spoken acknowledgement from code when a delegation starts (WS-42, row 3); 3, a pre-started CLI for the orchestrator (WS-42, the unbuilt part of row 5); 4, `scripts/tts_ab.py` (WS-44, first half of row 9). The split is Claude's proposal under Larry's instruction; Larry's merge is the dispatch.
- **Evidence:** each package's "not built" state was read from `next` at `ddffee8` (the call sites and the function body for 1; the prompt rule and the bridge comment for 2; the fast-path log for 3; the missing file for 4). The new file names in the rows' Scope do not exist on `next`. `scripts/check_roadmap.py` on this branch: 0 errors, 0 warnings. WS-02's Scope is `jarvis/subscription.py`, owner `codex`.
- **Not done:** no status line was edited, so the Status, Remaining work and Next step lines of WS-39 to WS-42 are as stale as they were on `next`; the next daily batch folds the merged log files into them. No key is reserved here: packages 2 and 3 each need one, reserved by Codex's claim PR.
- **Next:** larry: merge this PR and the matching PR into `next`, then tell Codex "Take closure plan §10.9 package N per ROADMAP.md". codex: claim PR into `main` naming the branch, then the code PR into `next`.
