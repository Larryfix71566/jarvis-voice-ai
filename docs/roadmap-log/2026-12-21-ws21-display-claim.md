---
date: 2026-12-21
system: codex
rows: [WS-21]
prs: []
---

# WS-21 display recovery follow-up

Larry requested repairs after the second-monitor checks. This claim covers the stale pointer error and standalone test initialization. It leaves PR #171 and its acceptance checklist intact.

## Evidence

On installed revision `20430c6a`, a pointer request with one screen correctly reported an unavailable display. After reconnecting the C34H89x, the error remained through a successful transfer and a repeat. A separate network-denied full-console fixture from that revision reproduced both failures with synthetic weather on the physical screens. Its other 12 assertions passed. The isolated voice display audit suite aborted when `WindowLookup.swift` accessed `NSApp.windows` before AppKit initialization. All six methods passed after another suite initialized AppKit.

## Boundaries and verification

After this claim lands on main, Codex can correct the pointer notice lifecycle on next and initialize AppKit in the affected test suite. Verify both presentation and reuse, a later unrelated notice, a newer failure and superseded transfers. Run the audit suite first in a fresh test process and repeat the two-screen fixture. The installed console timeout remains undiagnosed. Live radar, spoken replies, connected inventory delivery and physical loss during confirmation remain open.
