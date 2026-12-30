---
date: 2026-12-30
system: claude
rows: [WS-17]
prs: []
---

# WS-17: a closed window no longer spoils the installer's undo, and its tests are made to run on a Mac

Follows #619, which was merged into `next` on 2026-12-29 (`3504e8c`) at `d4cd1862`, without these fixes. **Not cleared for use:** this version has not run on a Mac. Do not install with the installer from `3504e8c`.

## What was wrong

The Mac's bash 3.2 keeps text it could not write and adds it to the next output it captures. If the installer's output closed in the middle of an install, that changed the backup's checksum. The installer then refused its own good backup and left the new code and app in place. `ROLLBACK.sh` had the same fault; in a stand-in it also counted services as restarted when none had come up.

## What changed

- **`scripts/deploy_main.sh`:** after every message, text that could not be written is discarded, in the installer and in `ROLLBACK.sh`. The same is done when a hang-up or Ctrl-C arrives as the output closes. The closed output is noted in the log.
- **Fault and held tests:** they no longer need Linux-only attribute calls or GNU `sed`. No assertion was weakened.
- **Fault tests:** they run in up to four processes. A case without a result fails. Four cases were added, which makes 204.
- `bundle.sh` is unchanged.

## Evidence

All of it uses throwaway files and stand-ins. No real build, restart or rollback was run.

| Run | Code | Result |
|---|---|---|
| Mac, bash 3.2.57, both test files, portable tests only | tree `aa1383f3`, old installer | 300 passed, **1 failed**: the fault above |
| Linux, all four installer test files, Mac-like stand-ins | `0ad143bb` | 385 passed |
| Linux, all fault cases | `0ad143bb` | 203 passed |
| Linux, interruption and closed-output cases | `121f45ba` | 23 passed |
| Separate Claude review, all fault cases on a Linux build of bash 3.2.57 | `121f45ba` | 204 passed in 180 s |

- The new hang-up case fails without its line and passes with it.
- The reviewer's full unit run took 799 s on Linux, before the last one-line fix. #619's unit tests took 1,022 s on GitHub.
- Ordinary Linux CI uses a newer bash, so it cannot catch this fault.

## Left

- A Mac run of this version, with the tests unmodified.
- The self-edit check stops at 900 s. The margin is thin and has not been timed on Mortimer's virtual machine.
- `ROLLBACK.sh` files from earlier installs lack this fix. When its output is closed, `ROLLBACK.sh` ends with an error status even if it finished; the unfinished marker is the reliable sign.
- The other limits in the [log of #619](2026-12-29-ws-17-installer-correction.md) still stand.

## Next actor

larry: approve the Mac run, then merge if it passes. After that, Mac verification and installation (#618), starting with `e4588686`. The install stays on hold until Larry says otherwise.
