---
date: 2026-12-28
system: claude
rows: [WS-37]
prs: [597]
---
# 2026-12-28: WS-37 the §5.3 and §6.3 tests that were still unwritten, and mute from the command menu (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2, with Larry's Mac attached). Written, compiled and run by the main thread.
- **Go-ahead:** Larry, 2026-12-28 00:08 UTC: "Yes, do both" (watch #596 and start on the unwritten WS-37 interface tests). Claim: #466 on `main`. Branch `claude/ws37-interface-leftovers-20261207`, restarted from `next` at `f451fa1c`.
- **Plan:** `docs/plans/MORTIMER_INTERFACE_CLEANUP_PLAN_2026-11-18.md` §5.3, §5.4 item 3 and §6.3. These were the three items the 12-07 log left "not attempted without a compiler".

## One source change: mute from the command menu

Plan §5.4 item 3 says "The mute control is visible and works without the mouse." It did not, by default. The Mute button beside the orb is a Tab stop only when macOS's "Keyboard navigation" setting is on, which it is not by default (on this Mac the setting is unset). Holding Space is push-to-talk, not mute, and neither the command menu nor the app menus had a mute command. The command menu's "Sounds off" carries the keyword "mute", so typing "mute" there turned the sounds off.

- `Console/CommandPaletteView.swift`: a "Mute microphone" / "Unmute microphone" command (`.toggleMicrophone`), offered only while connected. It takes its rule, wording and symbol from `OrbMuteButton.presentation`, so the menu and the button cannot disagree. `commands(...)` gains a `micEnabled` argument.
- `Console/TopBarView.swift`: passes `client.micEnabled` and runs the command with `client.setMicEnabled(!client.micEnabled)`, the button's own action.
- Typing "mute" now finds the microphone first and the sounds second.

## Tests (`macos/MortimerHost/Tests/MortimerHostTests/`)

- **`KeyboardMuteTests.swift` (3, new).** Real key events on a real `JarvisClient` connected through a stub transport. (1) In the command menu, typing "mute" and pressing Return runs the microphone command, with the microphone on and off. (2) In the capsule, Command-K opens the menu, "mute" and Return mutes on the client and the transport, the same keys unmute, and no push-to-talk hold is left. (3) The Mute button's press action (what Space sends to it under "Keyboard navigation", and what VoiceOver sends) mutes, unmutes and renames the button.
- **`ConsoleCapsuleTests.swift` (2 added, now 9).** The microphone command exists only while connected and is named by state; "mute", "mic" and "microphone" find it before the sounds.
- **`ConsoleActionBarTests.swift` (rewritten around the capsule, 9).** The rendered tests mounted a standalone `ConsoleActionBar` above the stage. They now mount `TopBarView`, as `ConsoleView` does, at the console's real minimum width (900) with the stage at the tested width under it. `testTheCapsuleIsTheOneControlRowAtEveryWidth` (stage widths 520, 1000, 1600, 2560) counts each control once and requires: each of the five console controls exactly once; the brand, Glance, the command menu, Inspect and More in the capsule; none of the former second-row controls; and exactly one control that offers to connect, the one beside the orb (`orb.connect`).
- **`CompactConversationTests.swift` (fixture only).** Mounts `TopBarView` instead of a standalone control row, at the same real width. Its assertions are unchanged and pass.
- **`ThreadScrollRetentionTests.swift` (2, new).** A 60-row thread on the rendered stage, scrolled up with real scroll-wheel events. (1) The reader's offset and the rows in view are unchanged through a new turn (counted as "1 new"), other work starting and other work finishing, and the thread is the same view throughout. (2) The same when the stage changes width (1280, 1000, 1280) with the orb staying in the side rail.

## Finding: the reader's place is lost in three cases (not fixed here)

Measured with a temporary probe (never committed), wheel-scrolled 720 pt above the end of a 60-row thread on the stage:

| Change | Offset before | Offset after | Scroll view | "N new" shown |
|---|---|---|---|---|
| New turn | 1657 | 1657 | same | yes |
| Other work starts, then finishes | 1657 | 1657 | same | n/a |
| Width 1280 to 1000 to 1280 (rail both) | 1657 | 1657 | same | n/a |
| Width 1280 to 700 (orb from rail to bottom strip; rail needs 773) | 1657 | 2558 = end | **new** | no |
| First result arrives (thread alone to thread beside the carousel) | 1657 | 2677 = end | **new** | no |
| "Expand voice" (and back to compact) | 1657 | 2661 = end (2377 = end) | **new** | no |

In each of the last three, `AdaptiveStageView` puts `ConversationThreadView` in a different branch of its body, so SwiftUI builds a new thread with fresh state, which starts at the newest turn and has forgotten that the reader had scrolled up. That contradicts the thread's own rule ("When he has scrolled up to read, new turns are counted for a 'New' button instead of moving the text under him"). The orb changes between the rail and the bottom strip when the window crosses 1180 pt wide (`AppTuning.wideLayoutMinWidth`) or the stage crosses 773 pt, which opening or widening the drawer can do (`AdaptiveLayoutMetrics.drawerWidth` leaves the stage at least 512 pt, not 773).

§6.3's "when the orb moves" is the move from the centre, and that happens only from an empty thread, where there is no place to keep. So no passing test can be written for "scroll position is kept when the orb moves" beyond the rail case above, and none was faked: the three failing cases are recorded here and in the test file's header, not asserted, expected-to-fail or skipped. A fix means the stage keeping one thread across its layouts, or the reader's place living in a store; either is a layout change in `AdaptiveStageView.swift`, beside the orb's timing-sensitive view tree, and needs Larry's go-ahead.

Two smaller facts from the same run:

- Moving the scroll view's clip view directly (what `CC7aThreadAcceptanceTests.scrollToFraction` does) was not seen by the thread as the reader leaving the end in these fixtures: the next turn or working line took it back to the end, with no "N new". A wheel event was seen every time. The CC7a tests pass, so nothing is claimed about them; the new tests use the wheel.
- The test process could not turn "Keyboard navigation" on for itself (`AppleKeyboardUIMode` in the argument domain; `isFullKeyboardAccessEnabled` stayed false). So Tab reaching the Mute button is not tested. It can be checked by hand with the setting on.

## Evidence

Larry's Mac, in my own clone from GitHub outside every checkout (`~/mortimer-claude-check-e458868.NmAH5UQy/orb`, reused from the 12-27 release check for its build cache; no `git` in the Mac repo or production). Local time is EST, 2026-12-27 (2026-12-28 UTC). The screen was locked for all of it.

- 19:18, `9550916`: `swift build --build-tests` compiled with no errors.
- 19:22, `dcf5c85`: first run of the five classes, 25 tests, 13 failures. All were in my new tests: the brand read from the wrong attribute (4), the "Keyboard navigation" test (4), and the scroll tests (5), which moved the clip view and included the rail-to-bottom case. Each is described above.
- 19:25 to 19:31: three probe runs (5, 7 and 4 probe tests), the table above.
- 19:32, `d7cfadf`: the five classes, **25 tests, 0 failures**: `CompactConversationTests` 2, `ConsoleActionBarTests` 9, `ConsoleCapsuleTests` 9, `KeyboardMuteTests` 3, `ThreadScrollRetentionTests` 2. Load 2.77 2.00 1.87 at the start.
- 19:33 to 19:36, `d7cfadf`: the whole MortimerHost package with plain `swift test`: **874 tests, 24 failures, all 24 in the 5 `WindowVisibilityTests`**, the same 5 tests and the same count that failed in the locked run of the 12-27 release check and passed once the screen was unlocked ([log](2026-12-27-ws-17-release-check-9f77a014.md)). The screen was locked at the start and the end of this run, so those 5 are not verified here and nothing is claimed about them. 874 is the release check's 867 plus the 7 new tests. No other test failed. 4 `PhoneRemoteAuthorityProcessTests` skipped themselves, as they do outside the release script ("focused process test requires the ..."); they are not touched by this change. Load 2.00 1.93 1.85 at the start, 2.27 2.11 1.94 at the end. The orb timings in this run do not count (locked screen).

## Not done, not verified

- The three cases in the finding are not fixed.
- Tab to the Mute button with "Keyboard navigation" on: not tested (above).
- Nothing was looked at in the running app; these are rendered fixtures in the test process.
- CI's Swift jobs on #597 (hosted runner) are the first run off this Mac, and they started after this log was written; their result is not recorded here. The new tests send synthesized key and scroll-wheel events, which have only been run on Larry's Mac.
- Not checked by mutation: that `KeyboardMuteTests` fails without the new command. By reading, "mute" would then run "Sounds off" and both tests would fail at their first assertion.

- **Next actor:** Larry: merge, and decide whether the reader's place should be fixed (it would be a new change on this row).
