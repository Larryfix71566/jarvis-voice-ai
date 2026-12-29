---
date: 2026-12-29
system: claude
rows: [WS-17]
prs: []
---

# WS-17: `deploy_main.sh --next COMMIT` installs a chosen commit of `next`

Second of the two installer pull requests Larry approved on 2026-12-29. The claim is CX-49 on `main`; merge it first.

## What changed

- `--next COMMIT` targets one commit of `next`. It needs the full 40 characters, and the commit must exist and be on `origin/next`. It is refused together with the held options.
- Without it the script still targets `origin/main`.
- Either target must contain the installed build. A run on `main` while a `next` build is installed now stops before anything changes. `ROLLBACK.sh` is still the way back.
- The log and the receipt (`source_branch`) name the branch.
- After a deploy that changed `services/mortimer-speech`, the script says that service needs its own restart. It does not restart it.

Verification, backup, held modes and the rollback script are unchanged. This replaces the hand-edited copy used for earlier installs of `next`.

## Evidence

`tests/unit/test_deploy_main.py`, `test_deploy_held.py` and `test_deploy_verify.py`: 154 passed on Linux, Python 3.11. The new cases run the script against real throwaway git repositories and stop at the missing production Python, before verification.

Not run: the script on a Mac, under the Mac's bash 3.2, or past the target step. The receipt field and the speech reminder have no test.

## Next actor

larry: merge after the claim. Its first use is the build after `e4588686`.
