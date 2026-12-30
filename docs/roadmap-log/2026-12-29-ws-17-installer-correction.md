---
date: 2026-12-29
system: claude
rows: [WS-17]
prs: []
---

# WS-17: the installer no longer reports, restores or replaces what it has not checked

Corrects `scripts/deploy_main.sh` and `macos/MortimerHost/scripts/bundle.sh` after faults were reproduced on the installer from #613. **Not cleared for use.** All evidence, on Linux and on a Mac, comes from throwaway files and stand-ins.

> **Correction, 2026-12-30:** #619 was merged before the blocker below was cleared. A later Mac run found one more installer fault. The fixes, and the current next step, are in [the follow-up log](2026-12-30-ws-17-installer-closed-output.md), which replaces *Next actor* here.

## What changed

- **Building:** the target's own `bundle.sh` runs unchanged in a private folder. Older versions delete the app beside them before they make the new one. `swift` still compiles in production, so the path compiled into the app stays the same. The finished app is checked and then exchanged with the installed one in one step.
- **Backup:** the archive and the app copy are compared with production. Their checksums are kept in `ROLLBACK.sh`, which checks them before it changes anything.
- **Rollback:** edited files are moved into the backup, and git may not overwrite. Newer untracked files stay. One install or rollback runs at a time, and each clears only its own marker.
- **Restart and receipt:** every service must accept the restart and run as a new process. The last check comes before the receipt, so the receipt and the exit status agree.
- **Log:** a named pipe replaces `/dev/fd`. Without a log the installer refuses to run.
- **Backup compared with production:** the backup is unpacked as a rollback would do it. A missing or extra file, or a difference in contents, permissions or attributes, stops the install; a last look just before the first change stops it if production moved since. A held backup with macOS `._` entries it cannot restore exactly is refused, at backup time and again before a held rollback touches anything.
- **`bundle.sh`:** the new app is made beside the current one and exchanged in one step, or not at all.

## Evidence

The installer code did not change after the full Linux run: `scripts/deploy_main.sh` is blob `eb0fd362` and `bundle.sh` is `791c7602` in every run below.

**Linux, stand-ins for every Mac command**

- `tests/unit/test_deploy_faults.py`: all 198 cases it then had passed, run in four parts. The build cases use the real older `bundle.sh` (blob `4b81408c`, in `e4588686` and `f2df1002`) and the new one.
- `test_deploy_held.py`, `test_deploy_main.py`, `test_native_bundle.py`, `test_deploy_verify.py` and `tests/ci`: 219 passed.
- Three fault tests were then corrected (below), which makes 200 cases. Only the 9 in the affected group were run again, and passed. The 200 have never been run together.

**Mac, synthetic, by Codex (macOS 27.0.1): two separate runs**

1. First run: 164 selected cases, 161 passed, **3 failed**. It covered 120 of the 198 fault cases and 44 held cases. The three assumed that `tar` behaves as on Linux. The Mac's keeps attributes, so two expected refusals did not come; it leaves out an own `._text`, so one expected install was refused. No tested data was lost.
2. After the tests were changed to set the `tar` behaviour they need: 5 selected cases, 5 passed. This does not turn the first run into a pass, and it is not a run of the whole revised file.

Both runs needed changes made outside the repository to work on a Mac: `sed` syntax in a stand-in, and helpers for `os.setxattr`, which macOS Python lacks. Separately, the attribute reader and `tar -xpzf` passed against real macOS calls.

**Not run:** 78 fault cases on a Mac; a real build, signing, service restart or rollback; a held install end to end; the full unit suite.

## Left

- **Blocker before merge or installation: the new tests do not run unchanged on a Mac.** An install runs the target's own unit tests there and accepts no failure or skip. A build that contains these tests would therefore stop in verification until they are made portable. `e4588686` does not contain them.
- The fault tests add several minutes to the unit suite.
- Creation times of files written again, and modification times of files git writes again, are never restored. Owners, access lists and Finder flags are not compared. `com.apple.provenance` differences are only listed.
- On the Mac, `tar` stores attributes as `._` entries, so held installs may always be refused. An own `._` file in production can also stop an ordinary install.
- An attribute or permission changed between the last look and git's write is lost.
- An edit between git's own check and its write can still be lost. Edits during the restart are reported, not undone.
- If the one-step exchange fails in a rollback, the app is briefly missing. Running `ROLLBACK.sh` again finishes it.
- Databases are not restored. The running speech service is not checked. `ROLLBACK.sh` files from earlier installs lack these protections.

## Next actor

Do not merge yet. larry: decide on a tests-only change that makes the new tests run on a Mac. claude: make it if approved. codex: then run them there unmodified. larry: review and merge. codex: after that, Mac verification and installation, starting with `e4588686` (#618). The install stays on hold.
