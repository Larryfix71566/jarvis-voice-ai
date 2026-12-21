---
date: 2026-12-21
system: codex
rows: [WS-21]
prs: []
---

# WS-21 display recovery follow-up

Larry requested repairs after the second-monitor checks. This claim covers the stale pointer error, missing display inventory updates and standalone test initialization. It leaves PR #171 and its acceptance checklist intact.

## Evidence

On installed revision `20430c6a`, a pointer request with one screen correctly reported an unavailable display. After reconnecting the C34H89x, the error remained through a successful transfer and a repeat. A separate network-denied full-console fixture from that revision reproduced both failures with synthetic weather on the physical screens. Its other 12 assertions passed. The isolated voice display audit suite aborted when `WindowLookup.swift` accessed `NSApp.windows` before AppKit initialization. All six methods passed in two fresh processes when a separate launcher initialized AppKit before loading the unmodified bundle.

Two in-memory transport runs on the same revision showed a second problem. The pointer transfer placed a pinned fixture on the C34H89x, yet the last published inventory still identified a closed display. Returning the content left a previously published open display in the outbound inventory. The second run allowed 4.1 seconds after each action. A direct native inventory request reported the correct state, and a routed display request published the correct screen. These runs did not connect to the bot.

## Boundaries and verification

After this claim lands on main, Codex can correct the pointer notice and inventory lifecycle on next and initialize AppKit in the affected test suite. Verify both presentation and reuse, a later unrelated notice, a newer failure and superseded transfers. Verify outbound inventory after confirmed pointer placement and actual closure without polling or issuing a second request. Run the audit suite first in a fresh test process and repeat the two-screen fixture. The installed console timeout remains undiagnosed. Live radar, spoken replies, connected inventory delivery and physical loss during confirmation remain open.
