---
date: 2026-11-30
system: claude
rows: [WS-44, WS-37]
prs: [442]
---
# WS-44 / WS-37: a ring on the orb shows what runs locally and what runs in the cloud

System: Claude Fable 5.2, in Larry's Claude session during the 2026-11-30 Mac sitting. Larry asked for an indicator of local or cloud voice and model, chose "a segmented ring on the orb plus a status line", and on the question of the one-line rule in the interface cleanup plan accepted "ring always on, words on connect and on change, detail on hover" with "proceed".

- **Change, bot:**
  - New `jarvis/bot/route_status.py` (stdlib only). It describes hearing (speech to text), thinking (the voice model) and voice (text to speech) as `local`, `cloud` or `unknown`, with a provider name. It reads the service objects and the resolved voice route that `build_pipeline` built, not `.env`. A service it does not recognise is `unknown`, never local. "On this Mac" is claimed only for a loopback address. No address or credential is sent.
  - `jarvis/bot/pipeline.py`: `Runtime.voice_routes`; one assignment after the TTS block; one `voice/routes` app message on connect, after `voice/catalog`. One log line, `voice_routes hearing=… thinking=… voice=…`.
- **Change, app:**
  - JarvisKit: `AppMessage.voiceRoutes`, `VoiceRoutes`, and `JarvisClient.voiceRoutes` (cleared on connect start, disconnect and transport loss).
  - MortimerHost: new `Console/VoiceRouteRing.swift`, a static three-arc overlay (hearing, thinking, voice, clockwise from the top; heavy green is local, thin grey is cloud, dashed is not reported). It takes no pointer events and does not touch the orb renderer. `OrbStatus.derive` gains `routeLine` and `routeDetail`; `ConsoleNoticeState.routeNotice` shows the summary for 6 seconds on connect; resting the pointer on the orb for 0.6 seconds shows the provider line. Under the orb there is still one line.
- **Scope notes:**
  - WS-44's Scope excludes Swift until §10.4 row 11, so the app half is filed under WS-37 (interface cleanup, owner Claude), whose Scope holds `AdaptiveStageView.swift` and `OrbStatusLine.swift`.
  - Outside both rows' listed Scope: `JarvisKit/AppMessage.swift`, `JarvisKit/JarvisClient.swift`, `App/UICommandRouter.swift` (`ConsoleNoticeState` only), a second edit in `App/AppMessageRouter.swift`, and in `pipeline.py` the `Runtime` field and the on-connect send. The voice LLM block (WS-40) is read, not edited.
  - No new configuration key, port or launchd label, so nothing is reserved in §3.
- **Verified here (cloud sandbox):** `tests/unit/test_route_status.py` 51 passed; `tests/integration/test_bot_wiring.py` 66 passed (64 before, 2 new); removing the on-connect send, or describing voice from the wrong object, each fails a test. The JarvisKit fixture `voice_routes.json` is generated from the bot's message and a Python test keeps the two equal.
- **Not verified:** no Swift was compiled or run (no toolchain here; the changed Swift files parse cleanly with tree-sitter, which is a syntax check only). `swift test` for JarvisKit and MortimerHost, and the look of the ring on the Mac, are untested. Whether `.onHover` on the orb leaves its own pointer effect working is untested.
- **Rollback:** revert the PR. An app without this change ignores the new message; a bot without it leaves the ring and the words absent.
