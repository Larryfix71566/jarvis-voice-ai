---
date: 2026-12-23
system: claude
rows: [WS-21, WS-17]
prs: [575]
---

# Bring a result back from the external monitor, and give that window the main window's glass

Larry, 2026-12-23, after a session on installed `81506041`: "The weather card didn't move back to the main display when I requested it", and "the window for the secondary display should look like glass like when it is displayed in the main window but it doesn't".

## Cause

- **Return.** At 13:27:47 the voice model answered "Can you bring the weather back to the main screen?" with `result_reopen`. That action only selects a result. The app replied "Console action applied." and Mortimer said the card was back. The next inventories, at 13:28:10 and 13:28:29, still showed it on the C34H89x. No voice action returned a single result.
- **Glass.** The display window drew its cards with the plain `.display` material over an opaque background. The main window uses `orbGlassCard`.

## What changed

- **New `display_return` action.** It takes one result off the display and opens it in the main window. Other results stay, and the window closes only when nothing is left on it. It reports success only after the display has stopped showing the result.
- **Honest replies.** `result_select` and `result_reopen` now say when the result is still on the other screen.
- **Voice guidance** is in the system prompt. The tool descriptions are unchanged, because voice receipts are bound to their exact text.
- **Glass.** Every card in the display window uses the main window's `orbGlassCard`, including pinned cards.
- The console action list is now at its limit of 100.

## Evidence

- A router test replays the session: the reopen reply names the monitor, then the return brings the card back.
- Window captures of the main and display windows on the Mac show the same glass. The old display window was flat.
- Not yet tried with live voice or on the installed app.

## Installed evidence from the same session (`81506041`)

- The weather answer opened on the C34H89x by itself. The inventory reported it presented there, with the main window still in conversation mode.
- Asked what was on the other display, Mortimer answered correctly.
- Return to the main screen failed, as above.
- Not covered: transfer by pointer, the repeated request, unplugging during a transfer, and a request while unplugged.
- Deepgram: 193 of the 300 authorized seconds used.

## Next actor

larry: merge into `next`, then the release. The remaining WS-21 checks follow on the installed build.
