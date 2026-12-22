---
date: 2026-12-22
system: claude
rows: [WS-05, WS-40, WS-21, WS-17]
prs: [567]
---

# Two-part requests stop failing; results open on the external monitor

Larry, 2026-12-22, on `2ebd296`: "interface is working but thinks it is failing, also I am unable to move any of the results to the external monitor. by default they should appear on the external monitor if it is available".

## Causes

**False failures.** The 16:19–16:24 session refused five tool calls with `native_tool_refused condition=pending_in_flight`. Claude can ask for two tools in one reply. The CLI starts the first while the second is still being written, so the second reached Mortimer while the first was running. Mortimer read that as an overlapping request and ended the whole turn, after the first result was already on screen. Reproduced on `2ebd296` with the pinned CLI 2.1.291 and a tool that takes 2 s.

**Monitor.** The app saw the monitor all session, but no code opened the display window for a new result: a result went there only if that window was already open. Weather was main-window only (Larry, 2026-09-29). The command that moves a result was in toolbar menus for pinned or active results, not on the card.

## What changed

- **Tool calls.** A later call of the same assistant message waits, then goes out as its own batch when the running one returns. Overlap from a different message, an identical open call, an unknown tool and the call limit are refused as before.
- **Results.** An answer to the current request opens on the external monitor, weather and drawer results included, the newest in front. The conversation stays in the main window with the card in it. This replaces the 2026-09-29 weather rule when a monitor is connected.
- **Fallback.** With no external monitor, or if it does not confirm within 3.5 s, the answer opens in the main window as before.
- **Card button.** The front card has "Show on <monitor name>".
- **Unchanged.** Protected local results never leave the main window. Background and unrelated results stay cards. If the console itself is on the external monitor, results stay with it rather than moving to the Mac's own panel.
- **Evidence.** Each transfer writes one line with its outcome code to `logs/mortimerhost-window.log`.

## Not covered

- Swift was compiled and tested only by hosted CI, with the screens and the window faked. Nothing has run on Larry's monitor yet.
- The voice tool menu and the CLI arguments are unchanged, so the installed capability receipts should stay valid; the deploy checks them again.

## Next actor

- larry: merge, deploy, then ask for weather and radar together and check that both arrive and the monitor shows them; press the card button on an older result; unplug the monitor and ask again.
