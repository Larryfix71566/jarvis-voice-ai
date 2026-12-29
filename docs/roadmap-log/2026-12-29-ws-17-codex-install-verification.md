---
date: 2026-12-29
system: codex
rows: [WS-17]
prs: [618]
---

# WS-17 installation and verification assignment

Larry assigned Codex release verification and installation on the Mac. The first build is `e4588686e755bda991ad2e9233339fa73f4f2278` on `next`. Larry merges personally. Claude continues the backup and rollback repair under the separate [scope proposal](https://github.com/Larryfix71566/jarvis-voice-ai/pull/616). This claim changes no implementation or test files.

The installed checkout and app both reported `3b160fafcb1c62075456d55fde6632258705cc6a`. Git confirmed that commit is an ancestor of the first build and that the first build is on `origin/next` at `df78c863654d95e424866f60f1e7e948eb07f4e9`. The [December 27 release check](https://github.com/Larryfix71566/jarvis-voice-ai/blob/df78c863654d95e424866f60f1e7e948eb07f4e9/docs/roadmap-log/2026-12-27-ws-17-release-check-9f77a014.md) covered that build only.

In a disposable Mac fixture, default archive creation produced extra `._` files. Suppressing copyfile metadata removed those entries but left extended attributes in PAX headers. A separate diagnostic confirmed that the restricted process could write inside the fixture and could not write or extract into a writable peer directory. This does not validate either rollback path.

## Mac archive comparison

On macOS 27.0.1, Codex tested disposable files with system Python 3.9.6 and Mac tar. Source files included a mock tracked file, an untracked note with a synthetic extended attribute and, in a second fixture, an intentionally created `._note` whose bytes matched an AppleDouble member from the first fixture. The comparison used `tar -C "$source" -czf "$archive" .` and two separate destinations.

| Creation and extraction | Observed result |
| --- | --- |
| Default archive, native `tar -C "$dest" -xzf "$archive"` | The note and its test attribute returned. The intentionally created `._note` did not. |
| Default archive, Python missing-file loop from the supplied `da982f53` diff | The fixture without a genuine sidecar gained `._.`, `._note`, `._pkg` and `pkg/._core.py`. The note lost its test attribute. |
| `COPYFILE_DISABLE=1` on creation only | Neither extraction method restored the test attribute. Native extraction still omitted the intentionally created file. Python retained that file in the second fixture. |

The Python destination started with its mock tracked file already restored. The loop skipped existing paths and extracted missing members. Python 3.9.6 lacked `tarfile.data_filter`. This exercises extraction only. It does not run the installer, a full rollback or a candidate replacement. A check against the archive alone cannot establish that every source file was captured. Compare with the original source before switching the installed build.

## Ordinary rollback and the pinned build

`--next` rejects held options. The first build uses the ordinary rollback path and the older bundle script (blob `4b81408c5d689e621ec11088d2049eae67f8c487`). A held-mode check alone cannot qualify this installation.

An independent synthetic check used native tar to stage eight regular files, followed by `mv -n` on the same volume. All eight contents and modification times matched. Creation times differed on all eight files. With umask 022, 0664 became 0644 and 0775 became 0755. With umask 077, six of eight modes changed. These are extraction and move observations only. The full ordinary rollback still requires a pinned candidate and a Mac test with default metadata handling.

The installed checkout had one modified app report and 19 nonignored untracked regular files. The tracked version of the report is unchanged between builds. No untracked path collides with a target path, including case, Unicode normalization and file versus directory conflicts. One entry is under `data/`, outside the code archive. Preserve these entries independently of the code archive and recheck before and after installation.

Larry merges this claim. Codex will verify the exact installer candidate separately from the first build, including default Mac archives, ordinary and held rollback, preservation of legitimate files and refusal before changes when recovery cannot be assured. After the repair is verified and merged by Larry, Codex runs fresh release checks through the canonical installer for the pinned build and checks the installed revision and service health. No installation or acceptance is recorded here.
