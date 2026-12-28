---
date: 2026-12-28
system: claude
rows: [WS-37]
prs: [597]
---
# 2026-12-28: WS-37 the §5.3 and §6.3 tests that were still unwritten, mute from the command menu, and the reader's place kept (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2, with Larry's Mac attached). Written, compiled and run by the main thread.
- **Go-ahead:** Larry, 2026-12-28 00:08 UTC: "Yes, do both" (watch #596 and start on the unwritten WS-37 interface tests); 00:38 UTC: "Yes, open the WS-37 PR"; 00:40 UTC: "Fix the reader's place fault" (the finding below, fixed in this same PR). Claim: #466 on `main`. Branch `claude/ws37-interface-leftovers-20261207`, restarted from `next` at `f451fa1c`.
- **Plan:** `docs/plans/MORTIMER_INTERFACE_CLEANUP_PLAN_2026-11-18.md` §5.3, §5.4 item 3 and §6.3. These were the three items the 12-07 log left "not attempted without a compiler".

## Source change 1: mute from the command menu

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

## Finding: the reader's place was lost in three cases (fixed below)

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

§6.3's "when the orb moves" is the move from the centre, and that happens only from an empty thread, where there is no place to keep. When this was found, no passing test could be written for the three failing cases, and none was faked: they were recorded here, not asserted, expected-to-fail or skipped. Larry then asked for the fix.

## Source change 2: the reader's place is kept across a rebuild

Of the two ways to fix it, the stage keeping one thread view across all its layouts means restructuring the stage around the orb, whose frame time has a thin margin (worst p95 15.944 ms against 16.7 in the 12-27 release check). So the orb's part of the stage is not changed; the place is carried instead.

- `Console/ConversationThreadView.swift`: a new `ThreadReadingPlace` (a plain class, not observable, so writing it on every scroll invalidates nothing). The thread on screen records the row at the top of the view, how far down that row the view starts (a fraction, because the row is a different height at a different width), its follow state with the "new" count, and the items it had. A newly built thread starts from that: it scrolls the same row to the top and goes on counting, including turns that arrived during the rebuild. A reader at the newest turn has nothing recorded and stays at the end, following. A thread being removed cannot overwrite the place its replacement started from. If the row is gone, or in the new layout that place is the end, the thread starts at the newest turn.
- The same file, one change to existing logic: while the thread is scrolling itself to a restored position, a target past the end of the content now counts as reached at the end. Before, such a target was never reached and the thread stopped noticing the reader's scrolling until a trackpad gesture.
- `Console/AdaptiveStageView.swift`: holds the one `ThreadReadingPlace` and gives it to the thread in each of its three positions. When a full view takes the thread's place (Skills, the graph, the Atlas, workflows, a comparison) the place is cleared, so coming back opens at the newest turn exactly as before. That is deliberate: someone who left the conversation and comes back should see the latest answer.

Not changed: what the thread does inside one layout, and a thread hosted without the stage.

Tests, all in `ThreadScrollRetentionTests.swift` (now 11): the three cases above, each across the rebuild and back, with the "1 new" count kept and a second turn counted as "2 new" after the move; scrolling back to the end of a rebuilt thread follows new turns again; a reader at the newest turn stays there through all three rebuilds and goes on following; coming back from a comparison opens at the newest turn; and three tests of the place's own rules without a window. The rendered tests compare the row at the top of the view, not the offset in points.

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
- 19:51, `0581983`: the fix compiled; one new test helper did not (a default argument that builds a main-actor store). Fixed in `9806a1f`.
- 19:52 to 19:53, `9806a1f`: `ThreadScrollRetentionTests` 11, `CC7aThreadAcceptanceTests` 5, `CompactConversationTests` 2, `InterfaceCleanupPhase3StageTests` 7: **25 tests, 0 failures**.
- 19:53 to 19:55, the same commit with the fix switched off in the clone, then restored (`git status` clean at `9806a1f`): (A) the stage giving the thread no place: exactly the four tests that cross a rebuild with a reader scrolled up fail (17 failures; the reader was at row 33 and lands on rows 48 to 59, 0 pt from the end, "1 new" gone). (B) the stage not clearing the place for a full view: exactly `testComingBackFromAFullViewOpensAtTheNewestTurn` fails (720 pt from the end).
- 19:56 to 20:00, `9806a1f`: the whole MortimerHost package: **883 tests (874 plus the 9 new), 25 failures**: the same 24 in the 5 `WindowVisibilityTests` (screen locked at the start and the end), and 1 in `OrbShellFrameTimeTests.testC6ArcsAndRefractionAgainstSameSessionCrystal` ("arcs p50 regression": 1.82 ms against 1.10 times crystal's 1.605). No other failure. The same 4 `PhoneRemoteAuthorityProcessTests` skipped themselves.
- That timing test is not this change's. It draws the orb's shell on a bare `Canvas` (`ProbeView`); it builds no stage and no thread, so none of the changed code runs in it. In the failing run the heavier probe was the faster one (arcs plus refraction 1.52 ms, arcs alone 1.82), which the drawing cannot explain. Measured, screen locked, load 1.7 to 2.9: without the fix (`d7cfadf`) it failed 3 of 11 runs (the 19:33 full run, 4 in a row at 20:05, 6 alternating); with the fix (`9806a1f`) 6 of 14 (the 19:56 full run, 3 at 20:03, 4 in a row at 20:06, 6 alternating). The 4 in a row with the fix all failed, at the busiest moment; in the 6 pairs alternated between 20:08 and 20:14, one build then the other, it failed 2 of 6 without the fix and 0 of 6 with it. A slow median (1.69 ms or more) was as common without the fix (8 of 30 probe medians in the reruns) as with it (10 of 39). So: unstable on this Mac with the screen locked, with or without the fix. Whether it is stable with the screen unlocked was not measured here; the 12-27 release check passed it unlocked.
- GitHub's hosted Mac runner (Intel), `Swift (macos/MortimerHost)`: on `9806a1f` **911 tests, 0 failures**, 11 skipped by their own hosted-runner rules, none of them added here; `KeyboardMuteTests` 3 of 3 and `ThreadScrollRetentionTests` 11 of 11 passed there, so the synthesized key and scroll-wheel events work off Larry's Mac. All nine checks on `9806a1f` are green.
- The same job on the commit before the fix, `cdc5e83`, failed with 1 failure in 902: `MemoryGraphRenderingTests.testGraphLayoutsRenderAtCompactAndWideSizes`, line 21, `XCTAssertFalse(store.loading)`. That test waits at most 3 s (600 times 5 ms) for a memory-graph layout to finish. That runner was about twice as slow as the next one (the stress layout test before it took 12.3 s against 5.8 s; the whole suite 365 s against 274 s), and the layout did not finish in 3 s. Nothing in this PR touches the memory graph, and the test passed on `9806a1f`. The 3 s limit is a standing weakness of that test on a slow runner; it is outside WS-37's scope and is not changed here.

## Not done, not verified

- Whether a rebuilt thread shows its newest turn for one frame before it scrolls to the kept place. The place is applied after the first layout, so it may; a rendered fixture cannot show it. To look at in the running app.
- The orb's frame time with this change. The orb's views are not touched, but the stage holds one more value. The timing tests ran only with the screen locked, where their numbers do not count; the next release check measures them.
- Tab to the Mute button with "Keyboard navigation" on: not tested (above).
- Nothing was looked at in the running app; these are rendered fixtures in the test process.
- Why the orb timing gate failed in the 12:36 unlocked run. The comparison in "Unlocked run" below shows the fix does not move it; the cause of that one failure is not established.
- The hosted results above are for `9806a1f`. The commit that adds this log text changes no Swift file; its own checks are not recorded here.
- Not checked by mutation: that `KeyboardMuteTests` fails without the new command. By reading, "mute" would then run "Sounds off" and both tests would fail at their first assertion.

- #597 was a draft while the fix was built and checked, and was marked ready again afterwards.

## Unlocked run, 12-28 (Larry: "Mac is unlocked")

- 12:36 to 12:41 EST, `9806a1f`, screen unlocked at the start and the end, load 2.42 to 3.10: the whole MortimerHost package, **883 tests, 4 failures, all 4 in `OrbShellFrameTimeTests.testC6ArcsAndRefractionAgainstSameSessionCrystal`**. The 5 `WindowVisibilityTests` passed, so the 24 earlier failures were the locked screen. The same 4 `PhoneRemoteAuthorityProcessTests` skipped themselves.
- The 4 failures are the p95 limits, not the p50 one that failed locked: arcs p95 17.701 ms and arcs plus refraction 17.589 ms, each against 1.10 times crystal's 15.942 (17.536) and against the 16.7 ms frame. Crystal itself passed at 15.942; the 12-27 release check's worst was 15.944.
- The Mac was not quiet. One minute after the run: the ChatGPT app's Codex renderer at 26% of a core and its main process at 15%, WindowServer at 30%; Chrome, Safari, ChatGPT and Claude all showing. The 12-27 release check ran with Chrome and Safari hidden.
- Not established: whether the gate also fails without the fix under the same conditions. The comparison run (13:24 to 13:27, 3 alternating pairs) does not count: the screen had locked itself again before it (locked at the end; p95 about 3 ms on every probe, the locked signature, against 16 to 18 unlocked). For the record it failed 1 of 3 without the fix and 0 of 3 with it.
- 16:37 to 16:42 EST (Larry: "Mac is ready"), screen unlocked at the start and after every run, kept awake with `caffeinate`, load 2.54 to 2.97: the same test alone, 3 pairs alternating, `d7cfadf` (without the fix) then `9806a1f` (with it). **All 6 passed.** Median p95 per probe, crystal / arcs / arcs plus refraction, in ms: without 14.747 / 14.912 / 15.014, 14.612 / 14.651 / 14.675, 14.619 / 14.623 / 14.647; with 15.109 / 14.950 / 14.934, 14.581 / 14.617 / 14.646, 14.679 / 14.603 / 14.668. Worst p95 without the fix 15.014, with it 15.109, both against 16.7. p50 3.80 to 4.58 either way.
- So, measured: with and without the fix the gate reads the same, and passes. The 12:36 failure (17.7 ms) is not explained. Chrome, Safari and ChatGPT were still showing during the comparison, and the Codex renderer was at 18% of a core at its end, so "the other apps" is a guess, not a finding. The margin under 16.7 ms is thin on this Mac whatever the build, which the 12-27 log already said.
- GitHub: the cancelled `Swift (macos/MortimerHost)` job on `94e21cb` (same Swift code as the head; it ran 53 minutes with no log kept) was re-run once and passed in 11 minutes (02:13 to 02:24 UTC). Why the first attempt stalled is not known.
- GitHub, `386f401` (log only): `Swift (macos/JarvisKit)` was cancelled the same way, its test step unfinished after 54 minutes with no log kept (18:29 to 19:23 UTC). This PR changes no file in that package and that commit changes only this log. Re-run once: passed in 3 minutes (19:24 to 19:27 UTC). Two stalls of that kind in two days, in two packages; cause not known.
- **Next actor:** Larry: merge.
