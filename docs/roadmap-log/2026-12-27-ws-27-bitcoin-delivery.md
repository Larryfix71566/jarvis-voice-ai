---
date: 2026-12-27
system: claude
rows: [WS-27]
prs: []
---
# WS-27 Option 2: "show me the Bitcoin chart" opens the private chart card

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. Codex claimed this slice on 12-01 (#448, scope amended by #449). No branch, PR or code for it existed on 12-27, and Larry has authorized Claude to take Codex-mapped work. It follows that scope and uses the setting reserved there.

**Off until Larry sets `JARVIS_BITCOIN_SNAPSHOT_DIR`.** Unset, the request goes to the model as it does today.

## What it does

- Saying or typing "show me the Bitcoin chart" (and close variants) puts one private card on the Mac: the chart, with every figure as text under it. The host answers it, so no model sees the request, the prices or the card.
- The list of phrases is closed. "What's Bitcoin at right now?" is not in it, because this only knows the last daily close; that stays with the model.
- The spoken line has no figures in it.
- `snapshot.csv` and `manifest.json` are checked against each other on every request. If they do not match, the card says "No fresh call" and shows no price.
- Speaker, account-details and approval checks run before this, unchanged. As with the mail brief, only the app on this Mac gets the card.
- `/api/graph/bitcoin/image.png` on the admin sidecar draws the chart, behind the sidecar's existing sign-in. It answers 404 when there is nothing verified to draw.
- On the Mac, `DisplayContentView.swift` shows that one image for a payload that matches exactly. All other private images stay blocked. Contract 1.9 rule 2 records the exception.

One thing the scope did not mention: the app opens a card by itself only if it was told which request the card answers, and turns the host answers never told it. They do now, for this card. Without that it would sit behind "Open private result".

## Choices for Larry to check

- **A close counts as missed from midnight UTC**, with no allowance for the provider being late. For a short time each evening the card will say "No fresh call". The plan leaves the allowance to be measured per provider.
- **Nothing refreshes the snapshot.** The pinned one ends with the label 2026-11-30, so the card says "No fresh call" until both files are replaced. Fetching is outside this scope.

## Evidence

- 60 new Python cases and the existing suites around them. The end-to-end ones run spoken and typed requests through the real pipeline with no model call. 21 deliberate breaks each fail a case.
- The Mac test file was compiled with Swift 6.1 on Linux and its 3 tests passed against the real `AppMessage.swift` payload type. `DisplayContentView.swift` only had its syntax checked there: it needs SwiftUI, so CI's Mac job is its first real build.
- **Not checked:** the card on a real Mac, VoiceOver, or a real snapshot.

## Next actor

larry: merge after CI. Then set the folder for the bot and the sidecar, restart both, and say "show me the Bitcoin chart". Check that the chart opens without Inspect, that the text stays when the sidecar is stopped, and that sharing is off for the card.
