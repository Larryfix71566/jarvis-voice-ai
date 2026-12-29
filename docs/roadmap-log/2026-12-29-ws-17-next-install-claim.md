---
date: 2026-12-29
system: claude
rows: [WS-17]
prs: []
---

# WS-17 claim: install a chosen `next` commit with the repository's own script

Larry, 2026-12-29: "I approve all three of your current proposals: install e4588686 first as recommended, open the two installer PRs, and save the six project instructions as written." This is the first of the two. It changes documentation only: WS-17's Scope and Where, the `--next` reservation in §3, and CX-49.

## The changed copy, reviewed

WS-17's next step asks for the copy used on `next` to be reviewed against the repaired script. Read on the Mac, read-only, 2026-12-29: `~/mortimer-deploy-next-3b160fa/scripts/.deploy_next.sh`. The `deploy_main.sh` beside it is byte-identical to the one at `3b160faf`, `e4588686` and `next`. The copy differs from it in two lines: the target is a fixed commit, and the log label says `next`. Older copies were not read.

- It does not check that the commit is on `next`.
- Neither it nor the repository script checks that the target contains the installed build. `main` does not contain `3b160faf`, the build read on the Mac on 12-27.

## Next actors

- larry: merge this claim, then the script change into `next`.
- claude: the script change, on `claude/project-thread-lris2p`.

Nothing was run, installed or changed on the Mac.
