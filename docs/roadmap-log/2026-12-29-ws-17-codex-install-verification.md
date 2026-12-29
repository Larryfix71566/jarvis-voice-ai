---
date: 2026-12-29
system: codex
rows: [WS-17]
prs: []
---

# WS-17 installation and verification assignment

Larry assigned Codex release verification and installation on the Mac. The first build is `e4588686e755bda991ad2e9233339fa73f4f2278` on `next`. Larry merges personally. Claude continues the backup and rollback repair under the separate [scope proposal](https://github.com/Larryfix71566/jarvis-voice-ai/pull/616). This claim changes no implementation or test files.

The installed checkout and app both reported `3b160fafcb1c62075456d55fde6632258705cc6a`. Git confirmed that commit is an ancestor of the first build and that the first build is on `origin/next` at `df78c863654d95e424866f60f1e7e948eb07f4e9`. The [December 27 release check](https://github.com/Larryfix71566/jarvis-voice-ai/blob/df78c863654d95e424866f60f1e7e948eb07f4e9/docs/roadmap-log/2026-12-27-ws-17-release-check-9f77a014.md) covered that build only.

In a disposable Mac fixture, default archive creation produced extra `._` files. Suppressing copyfile metadata removed those entries but left extended attributes in PAX headers. A separate diagnostic confirmed that the restricted process could write inside the fixture and could not write or extract into a writable peer directory. This does not validate either rollback path.

Larry merges this claim. Codex will verify the exact installer candidate separately from the first build, including default Mac archives, ordinary and held rollback, preservation of legitimate files and refusal before changes when recovery cannot be assured. After the repair is verified and merged by Larry, Codex runs fresh release checks through the canonical installer for the pinned build and checks the installed revision and service health. No installation or acceptance is recorded here.
