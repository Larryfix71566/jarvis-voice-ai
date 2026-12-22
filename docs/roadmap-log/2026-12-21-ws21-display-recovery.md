---
date: 2026-12-21
system: codex
rows: [WS-21]
prs: []
---

# WS-21 supporting display recovery

Claim #555 landed on main at `5e8e1872`. Repair `fd7ecec5` builds on next `65588021` with that claim integrated. A confirmed pointer transfer clears its earlier display error without clearing a newer notice. Presentation and actual scene closure advance the inventory revision. The app publishes directly if the console window has already closed. The standalone audit initializes AppKit before looking up live windows.

## Evidence

On this Mac, the unchanged next build reproduced two stale warning assertions and three missed inventory updates. The isolated repair passed all 14 console and 12 transport assertions. A further run verified the closure update after removing the console view. The external display was the C34H89x. The console remained on the built-in screen, the pin survived, and the second request reused the window. The synthetic transport received the updated destination and closure without another request. The desktop was locked, so the checks used native window geometry, fixture view bitmaps and serialized messages.

All 242 selected native tests and 321 offline backend cases passed. The six audit methods ran first in a fresh XCTest process, without a launcher. The 31 supporting display tests cover rejected and superseded transfers, notice ownership, rollback, inventory and return. The roadmap checker and whitespace checks passed.

## Still open

Keep installed acceptance open. The tests used fabricated weather and a network-denied transport. Live radar, spoken confirmation, delivery to a connected bot and a physical unplug during confirmation were not exercised on this build. The installed console timeout remains unverified. No deployment, paid services, model activation or held-out trials.
