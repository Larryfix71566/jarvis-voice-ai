---
date: 2026-12-07
system: claude
rows: [WS-37]
prs: [473]
---
# 2026-12-07: WS-37 the plan §5.3 tests that were never written (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2). Written and read by the main thread; the helper that started on the composer tests stopped at the usage limit before producing a file.
- **Go-ahead:** Larry, 2026-12-08 02:53 UTC: "continue closing items". Claim: #466 on `main`.
- **Plan:** `docs/plans/MORTIMER_INTERFACE_CLEANUP_PLAN_2026-11-18.md` §5.3. Tests only; no source file changes.
- **New tests (`macos/MortimerHost/Tests/MortimerHostTests/`):**
  - `ComposerStagingTests.swift` (11). Paste, choose and drop each stage an item in `AttachmentStore` through `AttachmentIntake`, which is what the composer pill's "Paste content", its file importer and the whole-window drop modifier call. Paste: text is staged and not approved; an image is preferred over text; an empty clipboard stages nothing and says why (each on a private uniquely named pasteboard, never the general one). Choose: five chosen files stage four and the fifth is never read; a cancelled or unreadable choice stages nothing. Drop: dropped text reaches the store; only four of five providers are loaded; an unsupported type is refused with its reason; an empty drop is not accepted; a drop that completes after Clear does not come back.
  - `OrbMicPressTests.swift` (1). The interactive orb's accessibility press toggles the microphone on a real `JarvisClient` with a stub transport: one press mutes, a second unmutes, and no push-to-talk ownership is left behind.
- **Already covered, so not duplicated:** "Send is disabled until there is text" is `TypedComposerModelTests` (its `canSubmit` assertions).
- **Not tested here:** no Swift toolchain in the session; CI's Swift job is the first compile and the first run. Two assumptions only that run can settle: a uniquely named `NSPasteboard` is usable on the hosted runner, and `NSItemProvider` answers a `public.text` request from a `public.plain-text` data representation the way a real drag does.
- **Left from §5.3 and §6.3, not attempted without a compiler:** mute reachable by keyboard; `ConsoleActionBarTests` rewritten around the capsule; scroll position kept when the orb moves. A real drag session and the open panel themselves are not testable off a Mac.
- **Next actor:** Larry: merge.
