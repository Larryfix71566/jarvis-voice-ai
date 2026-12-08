---
date: 2026-12-07
system: claude
rows: [WS-37]
prs: [468]
---
# 2026-12-07: WS-37 interface cleanup leftovers (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2). Audited by three read-only helpers against `next` at `7664618`; the change was written by one helper and read line by line by the main thread.
- **Go-ahead:** Larry, 2026-12-08 02:02 UTC: "finish work on roadmap item - Interface and visualization", then 02:13 UTC: "you can take it all". Claim: #466 on `main`.
- **Plan:** `docs/plans/MORTIMER_INTERFACE_CLEANUP_PLAN_2026-11-18.md`. The audit found every on-screen bullet of §4.1, §5.1 and §6.1 in the source except §6.1's visual tuning (not started, waits on Larry seeing the layout) and the VoiceOver row time.
- **Change (paths under `macos/MortimerHost/`):**
  - **VoiceOver gets a transcript row's time.** `Sources/MortimerHost/Console/ConversationThreadView.swift`: the row carries the short time as accessibility custom content named "Time", at default importance, so it is offered on demand (VoiceOver's More Content) the way hover offers it to a sighted user. The row's label is unchanged ("You: …" / "Mortimer: …"), so the tests that match it are untouched. One helper, `ConversationThreadRowView.accessibilityTime`, makes the hover string and the spoken string the same. This closes the item the Phase 3 log left open after `accessibilityValue` came back empty on CI.
  - **Hold delay named once.** `Sources/MortimerHost/Console/VoiceWaveView.swift`: the orb's hold uses `OrbPushToTalkGuard.holdSeconds` instead of a second literal 350 ms.
  - **Two stale comments corrected.** The row's doc comment still described a hairline Phase 3 removed. `Sources/MortimerHost/Display/OrbGlassCard.swift`'s follow-glow comment quoted only the first measurement; it now gives both (first glow 3.92/12.899 ms against the card's 0.899/0.991, off by default in #418; masked spots 0.773/0.837 against 0.898/1.008 at `4ba18e6`, #420), taken from the two 11-24 logs.
- **Tests (new):** `TranscriptReadabilityTests.testAccessibilityTimeIsTheShortTimeShownOnHover`; `OrbMicTests.testHoldDelayIs350Milliseconds` and `testPressReleasedBeforeTheHoldIsAClickNotPushToTalk` (a press released before the hold returns nothing to restore, frees the shared owner and cannot be promoted late).
- **Not tested here:** no Swift toolchain in the session; CI's Swift jobs are the first compile. No test asserts that the hosted row exposes the custom content to AppKit, because whether it answers that selector could not be checked. Whether VoiceOver offers "Time" on the row is a listening check on the Mac.
- **Left, not built in this PR:**
  - Plan §5.3 composer tests that were never written: paste, choose and drop each staging an item; a whole-window drop reaching the store. The helper writing them stopped at the session's usage limit before producing a file.
  - Plan §5.3 and §6.3 rendered tests that were never written: a click on the orb toggling the mic, mute reachable by keyboard, `ConsoleActionBarTests` rewritten around the capsule, scroll position kept when the orb moves. Not attempted blind.
  - History in the Agents tab lists finished runs of this app session; the plan's §6.1 says "older sessions", which are one click further under "All runs". Relabel or change: Larry's call.
  - §6.1 visual tuning, the follow-glow decision, and the plan's §4.5, §5.4 and §6.4 checks on the Mac.
- **Next actor:** Larry: merge; on the Mac with VoiceOver on, move to a transcript row and open More Content (VO-Command-/): "Time" should be there. Claude: the unwritten tests above.
