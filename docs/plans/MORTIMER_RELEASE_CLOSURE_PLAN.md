# Mortimer release closure plan: acceptance on main, new interface on `next`

- **Status:** adopted 2026-11-11 (#327). The freeze is WS-33 and the WS-17 combined-source review claim. The three lanes are rows WS-34 (Claude), WS-35 (Codex) and WS-36 (Kimi), approved by Larry on 2026-11-11 (decision 6) and on `main` since #329. **2026-11-18: Mortimer is non-production; the freeze is lifted and acceptance moves to the enhanced build from `next`** (ROADMAP.md §0 rule 15).
- **2026-11-29:** §10 adds the program sequence for all open work, led by voice latency, the missing replies and local speech (row WS-44; Larry, 21:49:16 UTC, "Yes to both").
- **2026-12-01:** §10.9 dispatches four packages of the program to Codex (Larry, 03:29 UTC, "update the repo so that codex can handle some of the enhancement work too"); the owners are in ROADMAP.md rows WS-40, WS-42 and WS-44.
- **Source of truth:** this file. The Claude Doc "Mortimer combined implementation plan" in Larry's account mirrors it; when they differ, this file wins (ROADMAP.md §0 rule 11 still ranks ROADMAP.md above it).
- **Built at:** `origin/main` `4e58eaa`; checked again at `b9024ed` (2026-11-11, after #322 and #324). Line numbers below are from those commits.
- **Written by:** Claude (Opus), from Claude's 2026-11-10 deep review, the 2026-11-10 interface review and mockups, ROADMAP.md and AGENTS.md.
- **Interface design:** `docs/interface-research/orb-plasma/ORB_SPEC.md` is the approved direction (4 + 5 + 6), the palette and the orb spec that items C0b to C9 build. For the orb's own depth Larry picked refraction plus option 1's shadow (03:19:59); it is measured first (box 810), and the app's first Metal shader.

## Larry's direction

All times UTC, in his Claude Duet channel:

- 2026-11-11 02:35:41: "Take your picks", answering decisions 2 to 7 (§7). The orb design and its palette were approved before that in the same channel; this file records the palette as the coordinator relayed it.
- 2026-11-11 01:35:04: "so let's combined your findings from both the review and the interface enhancements into a single implementation plan that all three models can run. Revise the acceptance list to be in-line with the new interface design so that we dont waste time validating that has been changed. since this app is not currently in prod we can work quickly without worry about the app being used. that should reduce the projected timelines. I want to work thru this as quickly as possible."
- 2026-11-11 01:35:44, answering whether non-UI acceptance should run now: "Yes, run it now".
- 2026-11-11 01:58:16, answering whether main should freeze with the new interface on a `next` branch: "first let's seperate this plan so that kimi and codex can help with development, the division should not be absolute but a guide to keep the models from stepping on each other, then we should freeze main and begin".
- 2026-11-11 01:59:13: "additionally this plan needs to be sync to the repo so that each model has access".
- 2026-11-18 01:22:44: "ok, I dont really want to waste time on this. I wan to get to the enhanced developement and then test from there. I want it to be noted in the roadmpa and new development plan that we are working on a nonprod application. we dont need precasutions afforded a prod app". This lifts the freeze, the acceptance-fixes-by-name rule for `main`, deploy holds and frozen-build revalidation reviews (ROADMAP.md §0 rule 15).
- 2026-11-18 01:26:12: "Yes, skip reviews", answering whether to drop the outside review for #379 and #375. Recorded as a general rule under the non-production direction: review before merge is optional and Larry merges at his discretion (ROADMAP.md §0 rule 14). Larry can narrow it.

## 1. How to use this plan

The lanes in §4 say who leads each piece of work. **They are a guide that keeps the three models from stepping on each other, not an exclusive claim** (Larry 01:58:16, and ROADMAP.md §0 rule 14). Any system that is not engaged may pick up an item no one is engaged on. Before starting an item:

1. Read ROADMAP.md on `origin/main` (§0, §2, §4) and this file on `next`.
2. Check that no open PR already touches the item's files: `gh pr list --base next` and `gh pr list --base main`.
3. If the item is in another lane, update that lane's row (Owner/Where for the item) in your PR, so the others can see who has it.
4. Stay inside the files listed for your item. If you must edit a file listed under another lane, say so in the PR body and add a line to ROADMAP.md §4.

No system reviews its own work (rule 14). Larry merges every PR. Since 2026-11-18 a review before merge is optional, so the Reviewer columns in §4 and the pairs in §8 name who to ask when a review is wanted, not a merge gate.

## 2. Branches

- **`main` is not frozen** (2026-11-18, ROADMAP.md §0 rule 15; it was frozen from `5777e98` on 2026-11-11). Docs and the daily batch still target `main`.
- **`next`** was cut from the freeze SHA and is the enhanced build that acceptance now runs on. All other work in this plan targets `next`: base your branch on `origin/next` and open PRs with `--base next`.
- **Fixes found in acceptance** branch from `next` and merge into `next`, like any other item. `main` is merged into `next` (a merge, no rebase) whenever `main` carries docs or rules that `next` needs.
- **Closure:** when acceptance on the enhanced build has closed, Larry approves merging `next` into `main`. `scripts/deploy_main.sh` then deploys that build (it deploys only `origin/main`, line 383, and refuses production work missing from main, lines 407 to 420). Larry decides when to deploy; there is no deploy hold.
- **CI:** the three workflows trigger only on `main` today (`validate.yml` lines 2 to 6, `sandbox.yml`, `knowledge-base.yml`). The first PR into `next` (WS-34 item A1) adds `next` to those triggers; pull-request workflows run from the merge ref, so that PR checks itself.

## 3. Acceptance, split by what the new design changes

117 boxes in ROADMAP.md §2 at `4e58eaa`. The full revised list, with the rewritten boxes in full, is [`docs/acceptance/mac-acceptance-2026-11-11.md`](../acceptance/mac-acceptance-2026-11-11.md).

| Group | Boxes | When |
|---|---|---|
| Non-UI, run now | 9 | On the enhanced build (`next`); was the freeze build until 2026-11-18 |
| UI kept (the view inside doesn't change) | 18 open + 1 passed | Open ones on the enhanced build (`next`); was the freeze build until 2026-11-18 |
| UI rewritten for the new design | 19 | Once, on the final build |
| UI dropped (828, becomes a design rule) | 1 | Never |
| Non-UI, final build only | 11 | Release closure |
| Non-UI, blocked on unbuilt work or a decision | 54 | When the workstream unblocks |
| Non-UI, already checked | 4 | Done |

The rewritten boxes reach ROADMAP.md through WS-34 item C8, reviewed by Codex.

## 4. Lanes

Item ids are stable; sizes are estimates from line counts at `4e58eaa`, not measurements. Every item is a PR into `next` unless marked. **Every item includes its tests:** `macos/MortimerHost/Tests/**`, `macos/JarvisKit/Tests/**` or `tests/**` for the files it touches. The interface items (C*) were reviewed by a Fable 5.2 pass on 2026-11-11 (see the progress log); findings marked "direction 6" will be checked again when the orb and palette design is final.

### WS-34: Claude lane (Python, contracts, roadmap)

| Id | Work | Reviewer | Depends on | Files |
|---|---|---|---|---|
| A1 | Add `next` to the CI triggers | Codex | `next` exists | `.github/workflows/validate.yml`, `sandbox.yml`, `knowledge-base.yml` (trigger lines only; lands before B1) |
| A2 | Cut `next` from the freeze SHA | none | freeze SHA recorded | branch only |
| C0 | Contracts: block-kit `layout` schema for one composed answer, a typed-request client message, an approve/decline action (and whether it is a console action or a client message); design rule from box 828 | Codex and Kimi | A2 | `docs/contracts/**` (new), Python message types and their tests; if approve/decline is a console action, `jarvis/bot/console_protocol.py` and `tests/fixtures/command_console/protocol.json` |
| C0b | Colour and type tokens for the approved palette (decision 2): `listening` `#6673FF`, `user` teal `#2DD4BF`, `mortimer` rust `#E07020`, `ok` `#A6FFC1`, `approval` (the needs-you ring) `#FFD84A`, `error` `#FF598B`. All are new tokens; `amber`, `green` and `red` keep their values and meanings | Codex and Kimi | decision 2 (answered), final direction 6 | `docs/contracts/**` |
| C3 | Python composer: one composed answer per request, gathering every display emitter | Kimi | C0 | `jarvis/bot/display.py`, `jarvis/bot/compose*.py` (new), the display emit sites in `jarvis/bot/pipeline.py` (lines 1023 to 1077, 1120, 1323, 1374, 1560, 2545 at `b9024ed`), `handoff_tools.py`, `weather_tool.py`, `plan_watcher.py`, `research_watcher.py` |
| C7-py | Typed request and approve/decline handlers in the bot | Kimi | C0 | a new `jarvis/bot/typed_request.py`; registration lines in `jarvis/bot/pipeline.py` |
| C7b | Composer and ⌘K, and the typed-request send path in the app (moved from Kimi to balance days 7 to 11) | Kimi | C0, C1a, B1 green | `MortimerHostApp.swift` (`keyboardShortcut` and `CommandMenu` near line 276) or the key monitor in `ConsoleView.swift` (near line 225), `Console/AttachmentTrayView.swift`, `macos/JarvisKit/Sources/JarvisKit/ClientMessage.swift`, `JarvisClient.swift`, `ClientMessageTests` |
| C1b | Delete `web/`, `macos/MortimerShell`, `macos/GlassSpike`, `macos/VPIOBench` and what depends on them | Codex | B1, decision 3 | those paths; `.github/workflows/validate.yml` web steps (setup-node through the frontend build, lines 104 to 111 at `b9024ed`); `tests/unit/test_agents_yaml_frontend_parity.py`, `tests/unit/test_web_freeze_preflight.py`; `scripts/run_web.sh`, `scripts/mortimer.sh`, `scripts/build_shell.sh`, `scripts/deploy_main.sh` (lines 244, 418), `Procfile`; `CLAUDE.md`, `docs/REPO_MAP.md`, `macos/README.md`. Human-only, as a patch for Larry: `sandbox/profiles.py` (the `web` check), `sandbox/guest/hydrate.py`, `jarvis/selfedit/service.py`, `config/self_edit_allowlist.json` |
| B2 | Host and Origin allow-list plus a required header on mutating routes (admin, bot, costs) | Codex | A2 | `jarvis/admin/**`, `jarvis/costs_api.py`, the bot runner's middleware; the app's header line goes with C7b |
| B3 | Security modules and `config/model_access.yaml` into the self-edit deny tier | Kimi | A2 | patch only: `config/self_edit_allowlist.json` is a human commit (docs/plans/ALLOWLIST_SEQUENCE.md) |
| B4 | Off-disk backups: both databases, knowledge-base documents, vault-key export | Kimi | A2 | `scripts/backup_db.py`, a new restore check, docs |
| B6 | Split `jarvis/admin/server.py` (5,575 lines, 88 routes) into routers | Codex | B2 | `jarvis/admin/**` |
| C8 | Rewritten UI boxes into ROADMAP.md; box 549 ("one carousel owner on each screen") is reworded to match decision 4 | Codex | rows approved, decision 4 | ROADMAP.md acceptance lists |

Claude cannot run `swift test`; it writes no Swift until B1 shows the hosted runner builds and tests the app, and its Swift PRs (C7b) rely on that CI job plus a reviewer's local run.

### WS-35: Codex lane (CI, layouts, results, phone)

| Id | Work | Reviewer | Depends on | Files |
|---|---|---|---|---|
| C10 | Performance baseline for box 810 on the enhanced build (`next`; was the freeze build until 2026-11-18): Codex writes the steps, Larry runs them on the Mac | Kimi | a `next` build on the Mac | `docs/acceptance/**` |
| C1a | Delete layouts 0 and 1 in the app. Keep `OrbFieldView`'s compact mode, which layout 2 still embeds (`Console/AdaptiveStageView.swift` lines 115 and 130), until C6 replaces it | Kimi | A2, decision 3 | every file with `layoutVersion` (12 source and 13 test files at `b9024ed`: `grep -rl layoutVersion macos/MortimerHost`), including `App/InterfaceLayoutVersion.swift`, `MortimerHostApp.swift`, `ConsoleView.swift`, `App/AppMessageRouter.swift`, `App/SupportingDisplayCoordinator.swift`, `App/ConsoleActionCoordinator.swift`, `Display/DisplayWindowView.swift`, `WorkspaceView.swift`, `WorkspaceResultPane.swift`, `DisplayWindowStore.swift`, `Console/ConversationThreadView.swift`, `CommandConsoleView.swift`, `AdaptiveStageView.swift` |
| B1 | macOS Swift CI job: `swift test` for JarvisKit, MortimerHost and MortimerPhoneCore; extends WS-30's adopted `phone-core-swift` claim (ROADMAP.md line 1689 at `4e58eaa`) | Claude, Kimi | A1 | `.github/workflows/validate.yml` |
| B5 | Widen ruff from F821 to the pyflakes set; ship NLTK test data offline | Claude | B1 | `.github/workflows/validate.yml`, the lint fixes it forces |
| C4 | Swift block renderer that wraps the existing typed views | Kimi | C0, C1a | `Display/**`, `App/AppMessageRouter.swift`, `macos/JarvisKit/Sources/JarvisKit/AppMessage.swift`, `macos/JarvisKit/Tests/JarvisKitTests/Fixtures/` |
| C5 | Result carousel A, with "show all results" as B; flat fallback for Reduce Transparency and Reduce Motion; the reuse repair for box 196. Takes the result card and arrival notice out of the thread (`ConversationThreadView.swift` near lines 402 and 669) and the `result_next`/`result_previous`/`result_mode` actions. Acceptance: VoiceOver labels, keyboard paging, nothing shown by colour alone | Kimi | C4 | `Display/**`, `Stores/WorkspaceStore.swift`, `Stores/WorkspaceRecents.swift`, `Stores/DisplayResultStore.swift`, `Placement/**`, `App/ResponseResultRouter.swift`, `App/AppMessageRouter.swift`, `App/SupportingDisplayCoordinator.swift`, the carousel slot in `Console/AdaptiveStageView.swift`, those parts of `ConversationThreadView.swift` and `App/ConsoleActionCoordinator.swift` |
| C9 | Phone orb in the iPhone preview, synthetic levels until WS-30 phone voice exists. The orb renderer lives in the Mac app target and `ios/MortimerPhoneCore/Package.swift` has no dependencies, so C9 first moves `CometOrbRenderer` and `CrystalGlassRig` into a shared package both apps import (both are SwiftUI only) | Kimi | C6, decision 5 | `ios/**`, a new shared package and its `Package.swift`, the two renderer files (after C6 lands), `PhonePreviewUITests` |
| F1 | Acceptance fix (on `main` by name until 2026-11-18; now an ordinary fix into `next`): `PhoneRemoteAuthorityProcessTests.testOrdinaryUnknownWaitRetainsActualSingletonAfterPartialEOF` fails at `4e58eaa` (Kimi's revalidation, #325) | Kimi | none | `macos/MortimerHost/Sources/PhoneRemoteAuthority*/**` and its tests |

Interface-review findings whose files are in `Display/**` (the white-on-white export buttons, duplicated titles) ride with C4 or C5.

### WS-36: Kimi lane (review, design system, orb, thread)

| Id | Work | Reviewer | Depends on | Files |
|---|---|---|---|---|
| A3 | Combined-source review, production `b136a2a` to the freeze SHA (already claimed in WS-17); Kimi's own files go to Claude | Claude for the excluded files | freeze SHA | docs only |
| C2 | Add C0b's six tokens to `AppTheme` without changing `amber` (25 files use it for general warnings), `green` or `red`. Teal and rust already exist as `AppTuning`'s `userRGB` and `assistantRGB` (lines 125 and 126 at `b9024ed`); the tokens reuse those values, and the stale `#FFB454` in the doc comment at line 122 is corrected to `#E07020`. Check contrast of every new token on glass; fix the interface-review findings in these files. Moving call sites to the new tokens belongs to C5 (cards) and C7a (thread) | Codex | C0b | `App/AppTheme.swift`, `App/Glass.swift`, `App/AppTuning.swift`, `Console/TopBarView.swift`, `Console/ConsoleActionBar.swift` |
| C6 | Glass energy orb on the Mac: voice levels, thinking swirl, pointer bend, tap ripple; replaces `OrbFieldView`'s compact satellites. Builds `docs/interface-research/orb-plasma/ORB_SPEC.md`: a tap toggles the mic and a 350 ms hold is push-to-talk sharing Space's `pttOwned` guard (`MicControlsView.swift` lines 19 to 113), with a button role, since the orb view is not hit-testable today (`VoiceWaveView.swift` line 63); arcs probe in `OrbShellFrameTimeTests`; flash cap | Codex | C2, C5 (shares `AdaptiveStageView.swift`) | `Console/CometOrbRenderer.swift`, `VoiceWaveView.swift`, `CrystalGlassRig.swift`, `MotionPreferences.swift`, `WaveTuningView.swift`, `App/VoicePresentationState.swift`, the orb slots in `Console/AdaptiveStageView.swift`, `OrbFieldView.swift` (removal), `OrbShellFrameTimeTests` |
| C7a | Thread: activity row and inline approve/decline (reading the approval signal `hasPendingDraft` in `Stores/DisplayResultStore.swift`); Space reaches focused controls. Acceptance: VoiceOver, keyboard, nothing shown by colour alone | Codex | C0, C1a, C5 | `Console/ConversationThreadView.swift`, `MicControlsView.swift`, `CommandConsoleView.swift`, `App/ConsoleActionCoordinator.swift`, `Stores/ConversationStore.swift`; `ConsoleProtocol.swift` and `App/ConsoleActionRegistry.swift` if C0 makes approve/decline a console action |

Paths without a prefix are under `macos/MortimerHost/Sources/MortimerHost/`.

### Hand-off points (one file, two items)

- `.github/workflows/validate.yml`: A1 (Claude) first, then B1 and B5 (Codex), then C1b's web removal (Claude).
- `Console/AdaptiveStageView.swift`, the one place the thread, results and orb meet: C1a, then C5 (carousel slot), then C6 (orb slots) and C7a.
- `Console/ConversationThreadView.swift`, `App/ConsoleActionCoordinator.swift`, `Stores/DisplayResultStore.swift`: C1a, then C5 takes the result card, arrival notice and result actions, then C7a.
- `App/AppMessageRouter.swift`: C1a, then C4, then C5 (all Codex).
- `ConsoleView.swift`, `MortimerHostApp.swift`: C1a first; C7b builds on it.
- `macos/JarvisKit`: Codex edits `AppMessage.swift` (C4); Claude edits `ClientMessage.swift` and `JarvisClient.swift` (C7b).
- `jarvis/bot/pipeline.py`: C3's display emit sites and C7-py's registration lines; WS-17 and WS-05 hold other parts (§6). C3 lands first.
- `CometOrbRenderer.swift`, `CrystalGlassRig.swift`: C6, then C9 moves them into the shared package.

## 5. Sequence and estimates

| Days (from the freeze) | Claude | Codex | Kimi |
|---|---|---|---|
| 1 to 2 | A1, A2, C0 | C10 steps, C1a, F1 | A3 review |
| 3 to 6 | C0b, B2, B3, B4, C3, C1b (after B1) | B1, B5, C4 | A3 finish, C2 |
| 7 to 11 | C7-py, C7b, B6 | C5 | C6 (after C5's stage slot), C7a |
| 12 to 14 | C8, review | C9, review | C7a finish, review |

Agent-days per item (estimates): C0 1, C0b 0.5, C3 2 to 3, C7-py 1 to 2, C7b 2, C1b 1, B2 to B4 about 2, B6 2 to 3, C8 1; C10 0.5, C1a 1 to 2, B1 0.5 to 1, B5 0.5, C4 2 to 3, C5 3 to 4, C9 2 to 3, F1 unknown; A3 2 to 3, C2 1 to 2, C6 2 to 3, C7a 2. Speed basis: #171 (1,376 Swift lines, 1 day), #164 (769, 1 day), #216 (967, under a day), #198 (2,181, 3 days), #290 (7,272 Swift plus 25,040 Python, 8 days), from git merge history. Projected closure near 2026-12-09 if the freeze starts this week; a projection, not a measurement. The critical path is C0, C1a, C4, C5, then C6 and C7a.

The run-now acceptance batch (27 boxes) was to run on the freeze build. Since 2026-11-18 it runs on the enhanced build from `next`, with no A3-style revalidation before a deploy; the final build adds the 19 rewritten UI boxes, the 11 final-build boxes and five days of use.

## 6. Scope overlaps to record in ROADMAP.md §4

- `.github/workflows/validate.yml`: A1, B1, B5 and C1b here; WS-20 and WS-30 already claim parts.
- `scripts/deploy_main.sh`: C1b edits two lines; the file sits in WS-17's bounded scope (Codex).
- `jarvis/bot/pipeline.py`: C3 changes the display emit sites and C7-py adds registration lines; WS-17 and WS-05 hold parts (CX-26, CX-27).
- `sandbox/**`, `jarvis/selfedit/service.py`, `config/self_edit_allowlist.json`: C1b supplies patches; Larry commits them.
## 7. Decisions

Decision 1 (freeze with `next`) is Larry's 01:58:16 answer. Larry answered decisions 2 to 7 at 02:35:41 ("Take your picks"):

| # | Decision | Answer | Affects |
|---|---|---|---|
| 2 | Palette | the approved orb palette: listening `#6673FF`, user teal `#2DD4BF`, Mortimer rust `#E07020`, OK `#A6FFC1`, needs-you ring `#FFD84A`, error `#FF598B`; all new tokens, `amber` unchanged | C0b, C2 |
| 3 | Delete layouts 0 and 1, `web/`, MortimerShell, GlassSpike, VPIOBench | delete all | C1a, C1b |
| 4 | Second screen: carousel too, or keep its grid | keep the grid | C5 scope; box 549's wording (C8); the five WS-21 boxes stay in sitting 2 |
| 5 | Phone orb now on synthetic levels, or wait for WS-30 phone voice | now | C9 |
| 6 | Approve the WS-34 to WS-36 rows | approved | rows added in a separate docs PR |
| 7 | Parked WS-23 to WS-26 | parked until after closure | nothing here |

## 8. Review protocol

- Review before merge is optional since 2026-11-18 (ROADMAP.md §0 rule 14). When one is wanted, the reviewer named per item above is the first to ask; if that system is busy, any system other than the author may review.
- Swift PRs need a `swift test` run by Codex, Kimi or (after B1) CI, recorded in the PR body with counts.
- PR body: system, session reference, row and item id, files outside the item's list with the reason, and the commands run.
- Review verdicts go in a docs-only log under `docs/roadmap-log/`, never as an edit to the author's code.

## 9. Not tested

- That GitHub's hosted `macos-26-intel` runner with Xcode 26.3 builds and tests all three B1 packages (B1's first run settles it). The original `macos-15-intel` proposal cannot run JarvisKit or MortimerHost, whose manifests require macOS 26; an SDK alone does not satisfy the test executables' deployment target.
- That Liquid Glass stays readable on carousel panels at an acceptable GPU cost (a half-day spike in C5, then Instruments on Larry's Mac).
- That a typed request can reuse the bot's context-injection path (`jarvis/bot/late_result.py`, `pipeline.py` line 1581) as a real user turn with transcript and sensitive-turn handling intact (a C7-py unit test).
- Every size and day count in §5.
- What causes the `PhoneRemoteAuthority` failure (F1 investigates).

## 10. Program sequence from 2026-11-29 (WS-44)

This section orders all open Mortimer work. Its first priority is voice latency, the missing voice replies, and the move from ElevenLabs to local speech. Every other piece keeps its own row and plan; this section only sequences it. The voice work that had no row (the TTS provider switch, the turn-end wait and local speech) belongs to row WS-44, whose Plan field points here.

Source analysis, kept outside the repo in Larry's Claude Duet project files:
- `mortimer/arch-review-2026-11-29/ARCH_REVIEW_VOICE_LATENCY_2026-11-29.md` ("the review"), with `log-evidence.md` beside it.
- `mortimer/unified-plan-2026-11-29/MORTIMER_UNIFIED_PLAN_2026-11-29.md` ("the full draft"), which holds the long-form evidence, quotes and file references.

This section is the plan of record. Where the two differ, this section wins. Line numbers below are from `next` `228f850`. The full draft was written by Claude Fable 5.2 and checked against the repo by Claude Opus 5.5.

### 10.1 Larry's direction (UTC, Claude Duet channel)

- 2026-11-29 17:45:56: "Ok let's take this review and create an implementation plan but I want the new plan to consider and incorporate any existing plans that we have. I want all work merged intelligently into one cohesive plan. I want to prioritize the items in this latest review and the change from elevenlabs to local voice handling since we want that done by tomorrow."
- 17:47:51: "We can start with the preset voice for quick implementation knowing we will clone the voice in the end. I would say let's take what we need for the cloining before we change to the preset voice"
- 17:49:23: "If we can't clone directly then let's take current settings that make the voice sound like it does so that we can emulate it for our implementation"
- 21:49:16: "Yes to both". This answered two questions: should this plan live here with a new row WS-44, and should local speech run as its own process with its own Python environment rather than bumping numpy in the bot's environment?

### 10.2 What day 1 (Monday 2026-11-30) delivers, and what it does not

There is room for one deploy in a day: the deploy runs the full Swift and Python suites, which takes 20 to 40 minutes. So day 1 is a few small PRs into `next`, Larry merges them, he deploys once, and then runs the Mac steps in one sitting (§10.3).

**ElevenLabs is not switched off on day 1.** No TTS switch exists in the code yet. Kokoro needs numpy 2, while `requirements-lock.txt` pins `numpy==1.26.4`. And in the cloud container Kokoro was slower to first audio than ElevenLabs is on the Mac. ElevenLabs stays as the fallback until local speech passes its Mac check; its code is removed only after the cloned voice is in (§10.4, rows 1 and 11).

| Item | Row | Fits day 1 | What it is | Pass check on the Mac |
|---|---|---|---|---|
| A | WS-40 | yes, PR | Fix the bridge so it accepts a second tool call from the same assistant reply. Today `jarvis/subscription_tools.py` (around `:600-607`) refuses it when `self.pending` is non-empty, and `jarvis/bot/subscription_llm.py` (`:498-500`) then pushes only an error frame. Keep every other refusal: unknown name, bad or repeated id, bad arguments, the 32-call cap, and identical name plus arguments. Log which condition fired. On any failed voice request, speak one fixed sentence (`TTSSpeakFrame`, no model in the path). Add a unit test for two tool events in one message, and one for the spoken failure line. No new key. | One request that needs two specialists gets one spoken answer, two `subagent_done` lines and no voice errors |
| B | WS-44 | yes, no PR | Capture the `jarvis` voice before anything is switched. Save: its id and settings (`config/voices.yaml` `jarvis` entry; `eleven_flash_v2_5`, stability 0.5, similarity_boost 0.75 from `jarvis/bot/pipeline.py`); the raw JSON of `GET /v1/voices/<id>` and `/v1/voices/<id>/settings` (its `category` says whether this is a Voice Design voice); reference clips, each with a transcript file (two of 3-5 s, two of 10-20 s, two of about 30 s); and the 8 A/B sentences. Keep the original bytes plus a 24 kHz mono 16-bit WAV copy of each. Saved to `~/MortimerVoiceReference/<date>/` on the Mac, outside the repo, and backed up off the Mac. Claude writes the script; Larry runs it. | Every clip plays and has a transcript; both JSON files are saved; there is a copy off the Mac |
| C | WS-43 | yes, flags only | Turn on streaming and the pre-started CLI. The keys are already reserved: `JARVIS_VOICE_STREAMING_ENABLED=1` and `JARVIS_VOICE_EFFORT=low`. The CLI arguments change, so a new voice tool receipt is needed. | Receipt exits 0; no voice errors; talking over a reply does not break the next turn; median first audio is lower than the baseline taken earlier in the same sitting |
| D | WS-44 | yes, no PR | Measure Kokoro on the Mac in a throwaway venv: list the voices, synthesize "One moment." and the 8 sentences with a British male preset, record time to first audio and real-time factor, and watch CPU. | Go if first audio for a short opening sentence is about 0.4 s or less and the real-time factor is well under 1. The 0.4 s line is a proposal; Larry can set it |
| E | WS-44 | stretch | Run local speech as its own process (§10.5), with a thin TTS client in the bot behind `JARVIS_TTS_PROVIDER` (default `elevenlabs`). Reuse the design in `MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md` L1, L2, L5, L13 and Step 5: one factory module `jarvis/bot/providers.py`, the only place the switch is read, and the ElevenLabs key required only when the provider is `elevenlabs`. The default local voice is the preset chosen in D, not `af_heart`. `set_voice` does nothing while Kokoro is active. No Swift change. | All 13 turns are heard; no voice errors; barge-in still stops speech; first audio is within what item D accepted |
| F | WS-44 | measure only, small PR | Make the turn-end silence window a setting, `JARVIS_VAD_STOP_SECS` (default 2.5, so nothing changes until it is set). Add the `TURN vad_stop->first_audio` log line designed in LOCALVOICE, because today's clock starts after the wait. Rebuild the D-010 two-phrase test clip (exactly 2.000 s gap) with `say` and `ffmpeg`, then run it plus 10 normal turns at 2.5, 1.2 and 0.8 s. Never 0.2 s (`DEVIATIONS.md` D-010). | No pass line on day 1; this is the evidence for the turn-end decision |

Day-1 PRs in merge order:
1. This docs PR, into `main`.
2. Item A, into `next`.
3. Item F, into `next`.
4. Item E, into `next`, only if green.

Claude Sonnet 5.5 threads build A, E and F; plans and reviews use Claude Opus 5.5 or Fable 5.2. Nobody reviews their own PR; review before merge is optional.

### 10.3 The day-1 Mac sitting (outline; exact paste blocks are given on the day)

1. **From the phone, before the sitting:** revoke the retired Anthropic, OpenAI, Moonshot and DeepSeek keys, using `revoke-paid-keys-checklist-2026-11-28.md`. Leave OpenRouter.
2. **On the current build `0f72008`:**
   - Run the voice capture (item B), first, so it cannot be forgotten.
   - Run the Kokoro measurement (item D), which decides go or no-go for item E.
   - Back up `.env` and the vault.
   - Run C5 and C6 (the 13 turns and the latency probe, which give the buffered baseline) if they have not already been done.
   - Run the last-look checks 1 to 11.
   - Do three quick reads from the review: is pre-start on, did "One moment" play, and how long the CLI identity check takes.
3. **Deploy `next` once,** at the commit holding item A (and F and E if they merged), using the method in `redeploy-after-pr422.md` §1. Then make the first turn and check the receipt.
4. **On the new build:** run item A's check. Then remove the retired key names from `.env` and the vault, restart, and run `check_env` and the subscription probe.
5. **One flag at a time, each followed by a receipt and a measurement:**
   - streaming (item C);
   - the stop-window runs (item F);
   - Kokoro (item E), if step 2 was a go.
   Then decide what stays on overnight.

### 10.4 After day 1, in order

| # | Work | Row |
|---|---|---|
| 1 | Finish item E if it slipped. Then switch ElevenLabs off on the Mac, flag only, once E passes; the key stays in the vault until cloning is settled. | WS-44 |
| 2 | Turn-end option (b): a short wait, plus merging a follow-on utterance into the same turn if Larry speaks again before the reply starts. Built behind `JARVIS_VAD_STOP_SECS`; measured on the D-010 clip plus 10 live turns. Option (c), letting Deepgram Flux end the turn, is dropped: per D-010 it also split on the 2 s pause. | WS-44 |
| 3 | A code-side filler line as soon as a delegation starts; today only the model ever says "One moment". | WS-42 |
| 4 | Cache the per-turn CLI identity check (`jarvis/subscription_tools.py`, around `:153-169`). | WS-40 |
| 5 | Split routing: single-specialist requests go straight to `delegate_task`, `hand_off` is used only for multi-step requests, and the orchestrator's CLI is pre-started. This is a new tool menu, so it needs new receipts, and it is a design change to option B, recorded in WS-42's plan. | WS-42 |
| 6 | Measure the router model over 10 delegated turns. Stay on CLI 2.1.291 this week with a model that runs on it; Fable 5.2 needs CLI 2.1.321 or later, which voids every receipt, so treat the CLI bump as its own step with WS-41. | WS-42 |
| 7 | The rest of WS-40: confirm the keys are revoked; settle spoken-password guard decisions 1 to 4; fix the missing `JARVIS_SERVICE_TOKEN` for mcp-web, mcp-apps and mcp-selfedit. | WS-40 |
| 8 | WS-41 Mac proof: C6, then the 06:30 job and its spoken notice. | WS-41 |
| 9 | Cloning bake-off: Pocket TTS against Qwen3-TTS 0.6B on the Mac, using the day-1 reference clips and the 8 sentences. Measure time to first audio, real-time factor and peak memory, then run the blind A/B. `scripts/tts_ab.py` is built first. | WS-44 |
| 10 | Put the winning cloned voice behind the same provider key, served by the same speech process. Add a per-voice reference field in `config/voices.yaml` so `set_voice` works again. No pipecat upgrade is needed. | WS-44 |
| 11 | Remove the ElevenLabs code (about 39 files, plus `sync_voices.py`, Swift `AppMessage`/`JarvisConfig`, `status/providers.py`, `vault.py`, `model_prices.yaml` and the tests). Only after row 10, or after Larry accepts a preset voice for good. Needs an app rebuild. | WS-44 |
| 12 | Acceptance sittings 1 and 2, the rewritten UI boxes and C10. Held until rows 1 to 6 are in, so the build under test stops moving; only last-look checks run before then. | WS-09, WS-10, WS-11, WS-35 |
| 13 | The remaining closure-lane items (§4). | WS-34, WS-35, WS-36 |
| 14 | Merge `next` into `main` once acceptance closes (§2). | — |
| 15 | Local speech-to-text, only if the rule becomes "no metered bills at all". Deepgram takes 0.26 to 0.52 s and is not the bottleneck. | WS-44 |
| 16 | WS-27, WS-30 and the backlog are unchanged. | their rows |

Since 2026-12-01, rows 3 and 4, the unbuilt part of row 5 and the script in row 9 are Codex's: see §10.9.

### 10.5 Local speech runs as its own process (decided 21:49:16)

The bot's environment keeps `numpy==1.26.4`. Local speech runs as a separate localhost service with its own Python environment and its own numpy 2. The bot reaches it through a thin TTS client.

The reasons:
- With the flag off, nothing else changes.
- A failure is undone by turning the flag off, not by rolling back the day's deploy.
- The same socket can later serve Pocket TTS or Qwen3-TTS without a pipecat upgrade.

Reserved in ROADMAP.md §3: port `7863`, launchd label `com.mortimer.speech`, `JARVIS_TTS_PROVIDER`, `JARVIS_LOCAL_TTS_VOICE` and `JARVIS_VAD_STOP_SECS`.

A throwaway CI branch that bumps numpy in the bot's environment may be run for information only; it is never merged as part of this plan.

### 10.6 What this section supersedes

| Plan or run list | Effect |
|---|---|
| The 2026-11-29 review | Absorbed: fixes 1 to 8 are items A, C, E and F, and §10.4 rows 2 to 6. |
| `MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md` (backlog T3) | Partly replaced. Its non-goal 1 and R7 ("TTS stays ElevenLabs"), the `af_heart` default, the six-of-eight A/B as the gate for leaving ElevenLabs, and the assumption that local speech waits for the Mac mini are replaced. Still used as the design reference: L1, L2, L5, L13, Step 5, the `vad_stop` line, and §8 D. Unchanged: the local LLM, Whisper, relocation and hardware sizing. |
| `MORTIMER_PLATFORM_ROADMAP.md` R7 and T3.4 | Replaced by Larry's direction that ElevenLabs goes. |
| `MORTIMER_ORCHESTRATION_SPLIT_DESIGN_2026-11-23.md` (WS-42) | Amended: option B stays, routing narrows to multi-step requests only, and the filler and pre-start are added. |
| Voice-cloning shortlist (2026-11-27) and its Codex review prompt | Absorbed into §10.4 rows 9 and 10. Its line "Kokoro is wired behind `JARVIS_TTS_PROVIDER`" is wrong: at `228f850` the code has no such key and no Kokoro import. |
| Mac run lists `deploy-next-e655fbe-2026-11-24.md` parts C and D1, `c5-c6-after-c3`, `last-look-checks-after-c5-c6`, `revoke-paid-keys-checklist`, `redeploy-after-pr422.md` §1 | Absorbed into §10.3, wording unchanged. |
| Voice model bench, voice evaluation protocol, model-selection test plan | Unchanged, at lower priority: the review found model choice moves replies by only about 0.3 s. |

### 10.7 Open decisions (recommendations in brackets)

1. Which cloning model? Pocket TTS or Qwen3-TTS 0.6B. [Decide by the bake-off on the Mac, not by published figures.]
2. The router model and the CLI pin. [Stay on 2.1.291 this week; bump the CLI as one deliberate step.]
3. Turn-end option. [(b), after the day-1 measurements; (c) dropped.]
4. Where local speech runs. [TTS on the current Mac now, gated by item D. STT, the local LLM and relocation stay with the Mac mini.]
5. Who owns a Voice Design voice, and whether ElevenLabs' use policy limits using output as a cloning reference. Both unclear: the policy page could not be read. [Capture anyway (item B). If cloning stays unclear, emulate: tune a Kokoro preset, or a blend of presets, against the saved settings and clips.]
6. The pass line for item D. [About 0.4 s to first audio.]

### 10.8 Not tested

- Everything on the Mac: Kokoro's time to first audio, CPU use and sample rate there, streaming on a real CLI, and whether CLI 2.1.291 takes `--effort` together with `--include-partial-messages`.
- Kokoro's preset names (check with `Kokoro.get_voices()`), and whether pipecat 1.4.0's `TTSService` takes a small custom subclass cleanly (item E's unit test with a fake server settles it).
- Whether the four failures after 11:25 on 2026-11-29 were all the same bridge condition (item A's new log line settles it).
- Whether Mortimer's suite passes under numpy 2 (not needed under §10.5).
- Whether port `7863` is free on Larry's Mac (`lsof -i :7863` before first use).
- Kokoro in the cloud container (4-core Xeon, not the Mac), kokoro-onnx 0.6.1 with numpy 2.4: first audio 0.31-0.37 s for a short phrase, 0.73-1.34 s for 50-95 character sentences, real-time factor 0.23-0.37. ElevenLabs's first audio on the Mac is 0.12-0.26 s.

### 10.9 Packages dispatched to Codex (2026-12-01)

Larry, 2026-12-01 03:29 UTC, in his Claude session: "update the repo so that codex can handle some of the enhancement work too". Before this, every row in §10.4 was Claude's. These four packages were picked because nobody was working on them, each has a small, named set of files, and none needs the Mac to build. The split is Claude's proposal; it stands once this section is on `main`, and Larry can move any package back by editing the row.

"State" below was read from `next` at `ddffee8` on 2026-12-01.

| Package | §10.4 row | Roadmap row | What it is | State |
|---|---|---|---|---|
| 1 | 4 | WS-40 | Cache the CLI identity check. | Not built. `_validate_native_receipt` in `jarvis/subscription_tools.py` is called from the voice request path and from the pre-start (two call sites). Each call runs `claude_tool_runtime_identity()`, which starts `claude --version` and hashes the binary. Nothing is cached. |
| 2 | 3 | WS-42 | A spoken acknowledgement from code when a delegation starts. | Not built. The only acknowledgement is the model's own: prompt rule 1 asks for one, and since 2026-11-23 the bridge publishes that text with the tool batch. Whether it is heard before the specialist finishes has not been checked on the Mac. |
| 3 | 5 (the rest) | WS-42 | Start the orchestrator's CLI process ahead of the decision. | Not built. The fast path merged on 2026-11-30; its log says "The pre-started orchestrator CLI is not built". |
| 4 | 9 (first half) | WS-44 | `scripts/tts_ab.py`, the blind listening test the cloning bake-off needs. | Not built. The file does not exist. |

**How a package is taken.** The owner is already recorded in the row. Codex opens a claim PR into `main` that names its branch in the row's `Where` and reserves any new key in ROADMAP.md §3. The code PR then goes into `next` from a `codex/ws4x-…` branch, with its own `docs/roadmap-log/` file. Packages are independent; take them in any order, one PR each.

**Package 1: cache the CLI identity check (WS-40).**
- Files: `claude_tool_runtime_identity`, the call to it inside `_validate_native_receipt` and a small cache helper in `jarvis/subscription_tools.py`; new `tests/unit/test_subscription_identity_cache.py`. Nothing else in that file: the streaming and pre-start code beside it is WS-43's.
- Must stay true:
  - The check runs at least once per process, and again whenever the resolved binary's path, size, modification time or inode changes.
  - A failed check is never cached.
  - The version must still be one of `CLAUDE_NATIVE_VERSIONS`, and the cached value is the whole identity (path, version, sha256).
  - `scripts/verify_claude_developer_capability.py` and `scripts/verify_claude_tool_receipts.py` keep an uncached check. They compare the identity before and after a run on purpose.
- What this gives up: a binary replaced with the same size, modification time and inode is not re-hashed until the bot restarts. Say so in the PR; Larry accepts or declines it there.
- Tests: many validations start one subprocess; a changed file is checked again and a wrong version is refused; a failure is retried on the next call.
- Mac check (Larry): `scripts/latency_probe.py` on ten voice turns before and ten after. No pass line is set here.

**Package 2: a spoken acknowledgement from code (WS-42).**
- Files: new `jarvis/bot/delegation_ack.py`; one new constant in `jarvis/prompts.py` for the sentence; registration lines beside the agent-event handler (`on_agent_event`, the `delegate_start` case) and the hand-off block in `jarvis/bot/pipeline.py`; new `tests/unit/test_delegation_ack.py`.
- Must stay true:
  - One fixed sentence, pushed as a `TTSSpeakFrame`. No model is in the path.
  - At most once per user turn, and only if Mortimer has produced no speech or text in that turn before the first `delegate_task` or `hand_off` call starts. The model's own acknowledgement and this one must never both play.
  - No existing prompt literal changes. `SUPERVISOR_PROMPT` is pinned by a hash test.
  - Behind a new key, off by default, reserved in §3 first.
- First establish, from a bot log Larry supplies: on delegated turns today, is the model's acknowledgement spoken before the specialist's answer, with streaming off and with it on? If it already is in both, report that and build nothing.
- Design first: add the timing rule (what counts as "already spoke") to the WS-42 design as section 9b in the same PR.
- Mac check (Larry): on a delegated turn the sentence is heard once, before the specialist's answer, with streaming off and with it on.

**Package 3: a pre-started CLI for the orchestrator (WS-42).**
- Background: WS-42 design §4 measured about 0.47 s of CLI start-up in each routing decision, and expected a waiting process to remove most of it; that figure was not measured with a pre-start.
- Files: the `decide_route` call site in `jarvis/agents/orchestration.py`; the text-client pre-start it needs in `jarvis/subscription.py` (WS-02, Codex's own file); their tests.
- Must stay true:
  - Nothing changes unless `JARVIS_ORCHESTRATOR_ENABLED` is on, and a new key (reserved in §3) can turn the pre-start off for measurement.
  - A waiting process serves one decision and is then gone. It is stopped when the session ends.
  - The decision, its validation and its failure reasons do not change.
  - If the CLI's arguments change, the PR says so: capability receipts for that argument set must be produced again on the Mac.
- Mac check (Larry): `hand_off_decision` timing on ten two-specialist turns, with the pre-start off and on.

**Package 4: `scripts/tts_ab.py` (WS-44).**
- Base design: `docs/plans/MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md`, Step 5d. Files are written under shuffled names (`a1.wav` …) with a `key.json`; `--reveal` refuses to run until `scores.csv` exists, and the mapping is never printed before then.
- Changed for the bake-off (§10.4 row 9): compare two or more named sources, not ElevenLabs against Kokoro only. A source is one of:
  - the local speech service (`http://127.0.0.1:7863`) with a voice id;
  - ElevenLabs through `jarvis.bot.providers.build_tts`, while its code remains;
  - a folder of WAV files made elsewhere, one per sentence. The cloning candidates run in their own environments and arrive this way.
- A folder source may carry a `metrics.json` (time to first audio, real-time factor, peak memory). `--reveal` prints those beside the scores and does not compute them.
- Files: `scripts/tts_ab.py`; new `tests/unit/test_tts_ab.py` for the parts that need no audio (the shuffle, the key, the refusal, the reveal arithmetic).
- Not in this package: running Pocket TTS or Qwen3-TTS, choosing between them, and anything in `services/mortimer-speech/` or `jarvis/bot/providers.py`. Those stay with Claude (rows 9 and 10).
- Mac check (Larry): one run with two sources, scored blind, then `--reveal`.

**What Claude keeps:** rows 1, 2, 6, 7, 8, 10, 11 and 15; the second half of row 9 (running and choosing the cloning models); guiding the Mac sittings; and the daily batch. Row 13 is unchanged: WS-35 was already Codex's lane.

## Progress log

Only the daily batch PR adds lines here; other PRs record status in their own `docs/roadmap-log/` file (Larry, 2026-11-12 16:41:17 UTC, "Adopt the batch rule"; `AGENTS.md`, *Status records and the daily batch*).

- 2026-11-11: plan written and synced to the repo with the freeze docs PR (Claude). Freeze SHA not yet recorded: Larry is deciding whether the flaky `test_outer_task_deadline_covers_tool_execution` (seen in #324's CI) is fixed before the freeze.
- 2026-11-11: Larry's rule (02:07:51 UTC, "at least the enhancement planning"): interface planning runs on Fable 5.2. A Fable 5.2 review of the interface items, checked against the tree at `b9024ed`, changed §4 to §6: C1 split into C1a (app layouts, Codex, day 1) and C1b (`web/` and the old packages with their Python, sandbox, CI and docs fallout, Claude); C0b split out for tokens; C2 adds an `approval` token instead of recolouring `amber`; C7 split, with the composer half (C7b) moved to Claude; C10 added for the box 810 baseline; file lists for C3 to C7 and C9 completed; `AdaptiveStageView.swift` and three thread/result files added to the hand-offs; C9 gets a shared orb package. Before this, the plan's text was written by Claude on Opus; the deep review, UI critique, design directions 1 to 4 and the carousel idea it draws on were Fable 5.2.
- 2026-11-11: Larry answered decisions 2 to 7 (02:35:41, "Take your picks"). §7 records the answers; C0b and C2 carry the approved palette (errors are `#FF598B`, replacing the earlier proposed `#FF5C8A`); the three lane rows go to ROADMAP.md in their own docs PR. Four items still depend on the final orb design and are rechecked when the UI thread's Fable 5.2 pass lands: keeping `OrbFieldView`'s compact mode in C1a, the C0b/C2 tokens, C6's orb tap versus Space rule, and C9's shared package.
- 2026-11-11: #328 merged (`b2fbb2d`), giving the flaky deadline test headroom; #325 to #327 and #329 (docs) followed. Claude recorded `5777e98cf1cdbaa65eb13079044693794c071927` as the freeze SHA in WS-17's combined-source review claim on Larry's 01:58:16 direction and cut `next` from it (item A2).
- 2026-11-11: Larry approved the orb (03:07 UTC, "Looks right"); its spec and the mockups page are now in `docs/interface-research/orb-plasma/`. Claude rechecked the four orb-dependent items against it. (1) C1a still keeps `OrbFieldView`'s compact mode until C6, and C6 must move its pending-draft signal (`OrbFieldView.swift:289`) to the `#FFD84A` needs-you ring before removing it. (2) The C0b/C2 tokens match the spec unchanged; the muted arc grey `#5A6478` and the white core stay renderer constants, not theme tokens, and changing the idle `#7C8CFF` and the two nucleus tests needs Larry's OK (spec, Gates). (3) C6's tap versus Space rule is now settled by the spec (tap toggles, 350 ms hold is push-to-talk on the `pttOwned` guard); the C6 row says so. (4) C9's shared package still holds: the spec keeps `CrystalGlassRig.swift` and changes only `CometOrbRenderer.swift`, the same two files, and its arc-width floor is what keeps arcs visible at phone size. For the orb's own depth (his 03:12 question) Larry picked refraction plus option 1's contact shadow and cast light (03:18:31 "I think the third", 03:19:59 "I actually like the third but add the shadow from the first"). This adds to C6: a `layerEffect` Metal shader on the rail behind the orb, the app's first, and frame-time probes before the rest of the orb. The tilt-parallax fallback needs Larry's OK.
- 2026-11-11: A1 merged into `next` (#331), so validate, sandbox and knowledge-base now run on `next` pushes and PRs. C0 and C0b are drafted in #332 into `next` (`docs/contracts/MORTIMER_INTERFACE_CONTRACTS.md`, drafted on Fable 5.2); Codex and Kimi review it, and Larry answers its five §7 questions. C0 found that the `actions`-table draft gate is retired (`sandbox_required()` in `mcp_git` and `mcp_repo`), so `hasPendingDraft` has no live source; approve/decline is specified as a client-message pair, not a console action. WS-34 is now `claimed`.
- 2026-11-11: Larry's five §7 answers for #332 taken as the plan's picks (03:52:52, "Go with your picks"). Opened into `next`, all CI green: C0 types #336, C3 composer #344, C7-py handlers #345 (stacked in that order), B2 #342, B3 #343 (allowlist patch for Larry) and B4 #341. Kimi (B1 to B5, S1 to S4) and Codex (R1 to R3) requested changes on #332; it was revised at `14fa78b` (contract §8 maps each finding) and the code followed in #336, #344 and #345. Approve now settles only after its turn is enqueued, decline starts no model run, approvals are matched by operation identity, and composed messages carry a top-level `answer_revision`. Open for Larry: whether a bare yes with no tracked approval keeps going to the Supervisor (§3.10 rule 2).
- 2026-11-12: Claude did C8 in a docs PR to `main` (stacked on #333). The 19 rewritten UI boxes of `docs/acceptance/mac-acceptance-2026-11-11.md` section 4 are in `ROADMAP.md` in their own workstreams, unticked and tagged "(final build, C8)". Box 828 is now a design rule line. Box 549 is one of the 19 and now says the carousel is on the main screen and the second screen keeps its grid (decision 4). Codex reviews.
- 2026-11-12 (daily batch): A3, Claude's part. The Kimi-authored files excluded from Kimi's combined-source review (WS-31 NR1, WS-32 #275) are the approved bytes at the freeze; APPROVE, no release-risk finding (#349, [log](../roadmap-log/2026-11-12-ws-17-claude-a3-excluded-files.md)).
- 2026-11-12 (daily batch): Claude's nonauthor reviews of Codex's WS-35 PRs: C10 #335 APPROVE at `073c5ac` (#354, [log](../roadmap-log/2026-11-12-ws-35-c10-claude-review.md)); F1 #339 APPROVE at `baf4dfe` (#355, [log](../roadmap-log/2026-11-12-ws-35-f1-claude-review.md)); C1a #337 APPROVE at `7cc49f9` (#356, [log](../roadmap-log/2026-11-12-ws-35-c1a-claude-review.md)). B1 #338: the workflow is correct but not green (#347, [log](../roadmap-log/2026-11-12-ws-35-b1-claude-review.md)); its six hosted-runner failures are runner rendering, timing and OCR effects, not code bugs, with fix options for Larry and Codex (#357, [log](../roadmap-log/2026-11-12-ws-35-b1-runner-failures-claude-diagnosis.md)).
- 2026-11-12 (daily batch): C10 section 2 ran on Larry's Mac at the freeze `5777e98`: nine probes, all exit 0; medians crystal p50 6.150 ms and p95 13.499 ms, memory graph p95 9.656 ms, Skills selection-to-layout p95 13.402 ms wide and 7.958 ms compact. Section 3 waits on the freeze deploy (#339). Crystal p50 varied up to 23% between runs, so Larry set C6's rule (16:32 UTC, "Use your pick for C6"): five crystal and five arcs runs back to back in one session, comparing medians, 1.10× limits on p50 and p95, p95 under 16.7 ms; `ORB_SPEC.md` Measure first states it. Codex applies the wording to #335's section 4 after it merges (#358, [receipt](../roadmap-log/2026-11-12-ws-35-c10-component-baseline-receipt.md), [decision](../roadmap-log/2026-11-12-ws-36-c6-same-session-comparison-decision.md)).
- 2026-11-12 (daily batch): Larry adopted the daily status batch rule (16:41 UTC, "Adopt the batch rule"; §0 rule 16, `AGENTS.md`). From now on PRs record status only in their own log file and this log is filled by the daily batch PR (#359, [log](../roadmap-log/2026-11-12-ws-34-daily-status-batch-rule.md)).
- 2026-11-12 (daily batch): Codex's C0/C0b re-review: APPROVE at #332 `14fa78b`, with #334's R1–R3 and the origin-stamping note addressed. All five §4.3 greps ran (8/14/1/13/3 matches); only checks 3 and 5 meet their line allowlists today, and the legacy paths left are expected for C1a, C5 and C6. Source review only, no UI acceptance (#350, [log](../roadmap-log/2026-11-12-ws-35-c0-contract-rereview.md), [moved progress](../roadmap-log/2026-11-12-ws35-pr350-batch-rule-progress.md)).
- 2026-11-12 (daily batch): Kimi's independent reviews of Claude's docs PRs: #358 APPROVE at `6354680`, C10 medians recomputed from the raw files with no discrepancy (#360, [log](../roadmap-log/2026-11-13-ws-35-ws-36-pr-358-independent-review.md)); #359 APPROVE at `16ac1b9` (#361, [log](../roadmap-log/2026-11-13-ws-34-pr-359-independent-review.md)).
- 2026-11-12 (daily batch): Larry approved F1 #339 by name at 17:12:26 UTC ("I approve #339"), recorded on the PR under §0 rule 15. The merge decision is his.
- 2026-11-11 (daily batch, 11-13): the two C0/C0b reviews of #332 at `1f8aca7`, both CHANGES REQUESTED and both merged into `next`: Codex's R1 to R3 (fallback revision identity, direct-result completion, the legacy transcript-to-result route; #334, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-11-ws35-c0-contract-review.md), [moved progress](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr334-batch-rule-progress.md)) and Kimi's five blockers (self-contained approval identity, exact-operation correlation, local decline with no model run, enqueue before settle, sensitive-turn guards; #340, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-11-ws-36-c0-contract-review.md)). #332's revision at `14fa78b` answered both.
- 2026-11-12 (daily batch, 11-13): Merged into `next`: C0 types #336, C3 composer #344 and C7-py handlers #345 (PR state; no log files). B6 #353: the admin sidecar's 88 route handlers moved verbatim into 13 modules under `jarvis/admin/routes/`, `server.py` from 5,579 to 2,835 lines; routes 88 to 88, middleware 4 to 4, the same unit failure set before and after; #363 carries the docs follow-up ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws-34-b6-admin-routes.md)).
- 2026-11-12 (daily batch, 11-13): Codex's review of B2 #342 at `5d714af`: CHANGES REQUESTED against Larry's current criteria. R1: no native request sets `X-Mortimer-Client` (shared HTTP sender and the voice WebSocket); R2: a request without Origin is allowed, not refused; R3: a malformed numeric port raises ValueError instead of a controlled 403/4403; C1: the three request-guard config keys are not reserved in §3. Reviewer-local tests 81 passed; 16 ASGI behavior assertions; four port-defect reproductions. #342 merged into `next` at `e42d09a`, which refuses malformed ports (R3); R1, R2 and C1 are open (#351, [log](../roadmap-log/2026-11-12-ws-35-b2-request-guard-review.md), [moved progress](../roadmap-log/2026-11-12-ws35-pr351-batch-rule-progress.md)).
- 2026-11-12 (daily batch, 11-13): Codex's review of C8 #348 at `aed1409`: APPROVE. All 19 rewritten boxes open and final-build-only, box 828 a design rule, box 549 per decision 4; 120 open to 119, all 25 checked entries kept. Nits: the source checklist's box 549 still says one carousel owner on each screen; record C8's after-merge state (#352, [log](../roadmap-log/2026-11-12-ws-35-c8-review.md), [moved progress](../roadmap-log/2026-11-12-ws35-pr352-batch-rule-progress.md)).
- 2026-11-12 (daily batch, 11-13): Merged into `next`: C10 instructions #335 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-11-ws35-c10-baseline-instructions.md), [moved progress](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr335-batch-rule-progress.md), [row text](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr335-row-status-moved.md)) and C1a #337: layouts 0 and 1 removed, stored values migrate to 2, `appearance.set` rejects 0 and 1, the thread flag and compact `OrbFieldView` kept until C6; on source `69f9805` MortimerHost's app target ran 590 tests with 0 failures, and the authority target's one failure was F1's ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-11-ws35-c1a-layout-removal.md), [moved progress](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr337-batch-rule-progress.md), [row text](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr337-row-status-moved.md)).
- 2026-11-12 (daily batch, 11-13): B1 #338 merged into `next`: full `swift test` for JarvisKit, MortimerHost and MortimerPhoneCore on `macos-26-intel` with Xcode 26.3 (the plan's macOS 15 runner cannot run the macOS 26 targets). Hosted Swift 6.2.4 failed to type-check `SkillsWorkspaceView.swift:380`; Larry approved splitting the expression, after which 618 Host tests ran with 16 assertion failures in seven tests. Larry picked "Skip on GitHub only" (15:01 ET): six of those tests skip when `GITHUB_ACTIONS` is true and still gate on the Mac; the image-cancellation test stays enabled. The Scope line the PR carried is back in WS-35 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-11-ws35-b1-swift-ci.md), [moved progress](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr338-batch-rule-progress.md), [row text and Scope](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-pr338-row-status-moved.md)).
- 2026-11-12 (daily batch, 11-13): F1 #339 merged into `main` as `c23dda5`. The authority process test now skips when the optional owner harness is absent and finds Python through the existing helper; with the owner enabled, the authority suite ran 28 tests with no skips, and the full MortimerHost run 618 tests, 7 skips, 0 failures. Production source unchanged. Its handoff asks its author to merge `main` forward into `next` without rebasing; `c23dda5` is not in `next` yet (#339, [log](../roadmap-log/2026-11-11-ws35-f1-process-prerequisites.md), [moved progress](../roadmap-log/2026-11-12-ws35-pr339-batch-rule-progress.md)).
- 2026-11-14 (daily batch): A3 done. Kimi's combined-source review of production `b136a2a` to the exact head `c23dda5` (the freeze `5777e98` plus #339's test-only fix and later docs): APPROVE, no critical, high, medium or low finding and no fix PR requested. Kimi reviewed no Kimi-authored code; Claude's 11-12 review covers the two exclusions. Offline: 1611 passed, 130 skipped, 5 failed from the isolated runner's dependency paths and a timeout, not source defects; no Swift run. The verdict covers `c23dda5` only and is not deployment approval; the freeze-build deployment and the 27-box batch remain Larry's (#371, [log](../roadmap-log/2026-11-14-ws-36-kimi-a3-combined-source-review.md)).
- 2026-11-13 (daily batch, 11-17): WS-34, merged into `next`: C7b #365 (typed-request composer, Command-K, the app's `X-Mortimer-Client` header; the typed-turn foreground binding is left for C7a or C4, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws34-c7b-composer.md)); B2 follow-up #369 (R1: Python callers and the native voice WebSocket send the header; R2 and C1 wait on Larry, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-13-ws34-b2-client-header.md)); C1b #372 (`web/` and the old macOS packages deleted, the frontend build removed from `validate.yml`; the 14-file human-only patch is Larry's to commit, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-13-ws34-c1b-remove-web.md)).
- 2026-11-13 (daily batch, 11-17): WS-35, merged into `next`: C4 #366 (block renderer; local MortimerHost 621 tests, 7 existing skips, 0 failures, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws35-c4-block-renderer.md)); C5 #370 (result carousel with C4's identity integration as its first commit; local JarvisKit 261 and MortimerHost 659 tests, 0 failures, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-13-ws35-c5-result-carousel.md)); B5 #367 (full pyflakes and the pinned offline tokenizer; full lint waits on Larry's approved sandbox patch, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-12-ws-35-b5-pyflakes-offline-nltk.md)).
- 2026-11-13 (daily batch, 11-17): WS-36: C2 #364 merged into `next` (six palette tokens, all 30 surface checks at 3:1 or better, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-13-ws-36-c2-theme-tokens.md)). Larry added frame-rate-independent easing to C6 (20:05:53 UTC, "Add it to C6"), restating `ORB_SPEC.md` items 2 and 6 in time-based terms (#363, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-13-ws35-c6-frame-rate-independent-easing.md)). 11-14: C6 #373 merged into `next` (arcs on the crystal rig, dt-scaled easing, orb tap and hold, `OrbFieldView.swift` removed; paused Reduced Motion kept; orb slots pending at its log, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-14-ws-36-c6-glass-energy-orb.md)).
- 2026-11-17 (daily batch): WS-35 C10 external measurement claim landed on `main` via #377 (claim only, Larry-approved): Codex evaluates out-of-process input-to-presentation measurement on an unmodified `7e8adc9` build, stops at a design note if app changes are needed, Kimi or Claude reviews ([log](../roadmap-log/2026-11-17-ws35-c10-harness-claim.md)).
- 2026-11-17 (daily batch, 11-18): WS-13 #380 merged into `next` (`fd8ce2f`): the mail child configures logging, so `mail_account_done` lines with each account's failure reason reach `logs/bot.launchd.log`. Codex's review: COMMENT, no blocking defect; its C1 finding is reported addressed by Claude, not re-verified; hosted CI skipped the integration step and no Mac log is recorded ([log](../roadmap-log/2026-11-17-ws-13-codex-pr380-review.md), [author log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-17-ws-13-claude-mail-reason-in-bot-log.md)).
- 2026-11-18 (daily batch): Mortimer is a non-production application (Larry, 01:22:44 UTC). Via #383 on `main`: rule 15's code freeze replaced, review before merge optional (rule 14, C3), batch review optional (rule 16); Larry merges, no self-review, boxes ticked only with evidence. Frozen-build acceptance stopped: `7e8adc9` deployed 11-16 (M2), M6 and M7 pass, 548 and 802 unrecorded, box 201 failed (wall of text; not investigated); sittings 1 and 2 and C10's full scene move to the enhanced build on `next` ([log](../roadmap-log/2026-11-18-nonprod-no-freeze.md)). `main` merged into `next` via #384, docs only ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-18-merge-main-into-next.md)); the allowlist check skips pushes to `main` and `next` via #386 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-18-ws-34-allowlist-push-to-next.md)). Larry's C1b human-only patch merged into `next` via #382 (PR state; no log file).
- 2026-11-18 (daily batch): WS-35 C10 preflight #378 merged into `next`: no metric shown measurable on the unmodified `7e8adc9` build and no app change shown necessary; the external driver lacks Accessibility and event permissions and there is no offline scene entry point; app not run, n=0 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-17-ws35-c10-external-measurement-design.md)).
- 2026-11-18 (daily batch): WS-36, merged into `next`: C6 compile fixes #375 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-17-ws-36-c6-swift-build-fix.md)); C6 rendering repair #376, Kimi's work finished by Claude on Larry's "You fix it" with no test skipped or tolerance widened ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-17-ws-36-c6-rendering-test-repair.md)); C7a #385, moved to Claude under rule 14: the activity row, inline approve and decline, `hasPendingDraft`, Space routing and the typed-turn binding ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-18-ws-36-c7a-claude-activity-row-approvals.md)). Open into `next`, not merged: #387 (weather intent fix) and #388 (Fable visual review document) (PR state; no log files).
- 2026-11-18 (daily batch, 11-19): merged into `next` after the 11-18 batch: C3 composed answers on by default #390 (WS-34, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-18-ws-34-c3-composed-answers-default-on.md)); the weather fix #387 (no row): "Okay. Show me the weather." no longer parses "okay. show me the" as a place, and a bare city answering Mortimer's "which place" counts as the weather target ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-18-weather-filler-and-location-answer.md)); Fable's visual review #388 (PR state; no log file). Astra's independent interface review #391 landed on `main` (no row, documentation only, [log](../roadmap-log/2026-11-18-astra-independent-visual-review.md)).
- 2026-11-19 (daily batch): WS-37 interface cleanup, merged into `next`: Phase 1 #393, Phase 2 #397, the Inspect dot #401 (open decision 3) and the carousel orb glass #402; detail in the cleanup plan's §10. `main` merged into `next` via #395 (docs only, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-merge-main-into-next.md)).
- 2026-11-19 (daily batch): WS-38 request resolution: design note #400 and the 2A claim #403 on `main` ([log](../roadmap-log/2026-11-19-ws-38-request-resolution-design-note.md), [log](../roadmap-log/2026-11-19-ws-38-claim-2a.md)); 2A failure classes merged into `next` via #404 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-ws-38-failure-classes.md)).
- 2026-11-19 (daily batch): merged into `next`: WS-15 follow-up #398 (device fix on connect; the chip uses the device's label; Mac check open, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-ws-15-device-location-at-connect.md)); WS-35 B1 follow-up #396 (CC7a scroll test flake, [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-ws35-b1-cc7a-scroll-test-flake.md)); Mortimer's tone #399, which adds the WS-39 row and the `JARVIS_PERSONALITY` §3 reservation on `next` only, so `main`'s `ROADMAP.md` gets them at the next merge of `next` into `main`; `JARVIS_PERSONALITY=formal` restores the earlier persona ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-ws-39-mortimer-playful-tone.md)).
- 2026-11-24 (daily batch): WS-35 C9: claim #406 on `main` (no log); the disconnected iPhone preview orb #411 merged into `next`: synthetic levels only, explicit start and stop, C6 drawing moved into a shared local Swift package with a Mac adapter; hosted Mac package tests and the iPhone simulator UI test not yet verified ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-23-ws35-c9-iphone-preview-orb.md)).
- 2026-11-24 (daily batch): merged into `next` on 11-23, each adding its own row and §3 reservation on `next` only, so `main`'s `ROADMAP.md` gets them at the next merge of `next` into `main`: WS-40, the pay-per-token Anthropic, OpenAI, Kimi and DeepSeek API paths removed and voice on the Claude subscription, #407, then the tool capability receipts #410 (recorded in the WS-40 row on `next`, no log of its own); WS-41, the daily new-model check #409 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-23-ws-41-daily-model-check.md)); WS-42, the `hand_off` tool and text orchestrator behind `JARVIS_ORCHESTRATOR_ENABLED`, #413 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-23-ws-42-orchestrator-handoff.md)); WS-43, streamed voice replies and a pre-started Claude CLI behind `JARVIS_VOICE_STREAMING_ENABLED`, #414 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-23-ws-43-voice-streaming.md)). Also #412 (no row or log): scheduler, librarian, analyst, systems and background moved from Sonnet 5 to Sonnet 5.5 on Larry's approval, per its commit message. None of these has been run on the Mac yet; each row's next step is Larry's deploy and Mac checks.
- 2026-11-24 (daily batch): the weather backup fetch #415 (no row) merged into `next`: a reuse refusal that only means the retained card can't be reused now falls through to a live fetch; an intent mismatch reports `not_requested` instead of `invalid_request`; plain phrasing such as the 11-18 21:51 ET request reads as local; outcome lines are logged without place, coordinates or weather body. WS-17's refuse-without-fetching rule is reversed for those soft refusals at Larry's request ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-weather-backup-fetch.md)).
- 2026-11-26 (daily batch): WS-43 streaming #414 is merged into `next` and the row now says in-progress; Codex's first-turn warm-up and latency probe follow-up: claim #417 on `main`, #419 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-24-ws-43-codex-first-turn-warmup-latency.md)). WS-37: follow glow off by default #418 and redrawn #420, merged into `next`; detail in the cleanup plan's §10.
- 2026-11-26 (daily batch): merged into `next` 11-24 with no log file of its own: #421, which logs the cause class of a failed subscription voice turn (per its commit message); #422, which lets the Claude subscription route carry every privacy level while account and password details stay off every external route, on Larry's 21:05:48 UTC decision, and edits the WS-40 row and the model-use enhancements plan on `next` directly. The WS-39 to WS-42 rows still exist only on `next`, so `main`'s `ROADMAP.md` can't record #399, #409, #412, #413 or #422 against them until they reach `main`.
- 2026-11-30 (daily batch): WS-44 row, §10 and its §3 reservations via #431 on `main` (`f50b980`) ([log](../roadmap-log/2026-11-29-ws-44-program-sequence.md)); day-1 item F (`JARVIS_VAD_STOP_SECS` and the `vad_stop` latency line) #432 and item E (Kokoro as its own process behind `JARVIS_TTS_PROVIDER`) #434 merged into `next` 11-29, neither run on the Mac ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws-44-vad-stop-setting.md), [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws-44-local-speech-service.md)). Detail in the WS-44 row.
- 2026-11-30 (daily batch): WS-40, whose row is on `next` only, merged into `next`: the spoken password guard #424 (11-26), off by default behind `JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED`, with Larry's four design §7 decisions open and live speech untested ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-26-ws-40-spoken-credential-guard.md)); #429 (11-28, no log): voice turns on `d91a667` failed before sending because the console tool's 3,577-character description passed the 2,000-character cap, now 8,000, and `ModelExecutionInputError` detail is logged (per its commit message); §10 day-1 item A #433 (11-29): the native bridge batches a second tool call from one assistant reply instead of refusing it, logs `native_tool_refused condition=…`, and a failed voice request now speaks a fixed sentence; nothing proved on the Mac ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws40-bridge-second-tool-call.md)).
- 2026-11-30 (daily batch): merged into `next`: WS-37 Phase 3 and WS-38 1A together via #425 (11-26) ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-20-ws-37-interface-cleanup-phase3.md), [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-19-ws-38-fallbacks.md)); WS-35's memory graph frame-time self-check now compares main-thread work, #430 (11-28) ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws-35-graph-frame-sensitivity-check.md)). Detail in the rows and the cleanup plan's §10.
- 2026-11-30 (daily batch): on `main` 11-28, documentation only: WS-13 revision 9, a sectioned brief, #428 ([log](../roadmap-log/2026-11-27-ws-13-sectioned-brief.md)); WS-27 Bitcoin backtest, live price and brief lines #426 and the dashboard with reference bands #427 ([log](../roadmap-log/2026-11-26-ws-27-bitcoin-backtest-live-price-brief.md), [log](../roadmap-log/2026-11-27-ws-27-bitcoin-dashboard-bands.md)). Detail in the rows and the enhancement plan's §7.
- 2026-12-02 (daily batch): on `main` 12-01, Codex's enhancement packages #445 (`d952b52`; the same change into `next` via #446, `7ed2940`): rows WS-39 to WS-42 and five §3 reservation paragraphs copied from `next`, four §10.9 packages given to Codex (WS-40 package 1, WS-42 packages 2 and 3, WS-44 package 4) and CX-31 in §4 ([log](../roadmap-log/2026-12-01-codex-enhancement-packages.md)). With those rows on `main`, their status lines now record #399, #407, #409, #410, #412, #413 and #422.
- 2026-12-02 (daily batch): WS-40, merged into `next` 11-30: the council seats subscription models #436 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-council-on-subscriptions.md)); a Kimi Code CLI subscription route for the council #438, never run against a real Kimi binary ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-kimi-council-subscription.md)); the reviewed-fixture pin for it #439 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-kimi-pin-refresh.md)). WS-42: the single-specialist fast path #437, off by default ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws42-single-helper-fast-path.md)). Nothing proved on the Mac.
- 2026-12-02 (daily batch): WS-44, merged into `next`: the local/cloud route ring on the orb #442 (11-30; app half under WS-37) ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws-44-local-cloud-ring.md)); the designed jarvis-like voice behind `JARVIS_TTS_PROVIDER=designed`, off, #450 (12-01), emulated rather than cloned on Larry's "Let's emulate" ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws-44-designed-voice.md)). Neither run on the Mac. Detail in the WS-44 row.
- 2026-12-02 (daily batch): WS-45: claim #451 on `main` ([log](../roadmap-log/2026-12-01-ws-45-gateway-claim.md)); Phase 1 diagnostics and the stdio adapter #452 merged into `next`, Linux tests only ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws-45-phase1-diagnostics.md), [log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws-45-stdio-adapter.md)); Phases 2 and 3 parked by Larry 12-01, "Park Phase 2 and 3" ([log](../roadmap-log/2026-12-02-ws-45-phases-2-3-parked.md)).
- 2026-12-02 (daily batch): WS-27 and WS-13: #440 on `main` (brief's Bitcoin plain-English summary); Codex's Option 2 claims #441, #444, #448 and #449 on `main` (no logs); the foundation #443 and the chart renderer and result adapter #447 merged into `next`. Detail in the rows and the enhancement plan's §7.
- 2026-12-07 (daily batch): WS-44, merged into `next`: Codex's opt-in Full Isolation output effect in the speech service #456 (12-03), with first-PCM timings from Codex's Mac run that are not an acceptance result ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-02-ws-44-full-isolation-service.md)); #458 (12-07), which answers 503 instead of a silent 200 when Full Isolation receives no source audio, fake objects only ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-05-ws-44-empty-source-fallback.md)). On `main`: Codex's claim for §10.9 package 4, the blind listening script, #459 (12-06), not built ([log](../roadmap-log/2026-12-05-ws-44-tts-ab-claim.md)). Detail in the WS-44 row.
- 2026-12-07 (daily batch): WS-20, on `main` 12-06: the programme consolidation #460 added ROADMAP §0 rule 17 and §5.1 (nine programmes, superseded requirements, execution order); no row, checkbox or code changed ([log](../roadmap-log/2026-12-06-ws20-programme-consolidation.md)).
- 2026-12-07 (daily batch): WS-27 and WS-13, on `main`, documentation only: the brief's morning price block #457 (12-03) ([log](../roadmap-log/2026-12-03-ws-27-bitcoin-morning-price.md)); the Model Watch brief section and planned sandbox test coverage #461 (12-07) ([log](../roadmap-log/2026-12-06-ws-13-model-watch-brief.md), [log](../roadmap-log/2026-12-07-ws-27-model-watch-testing.md)). Detail in the rows and the enhancement plan's §7.
- 2026-12-07 (daily batch 2): WS-34 and WS-35, merged into `next`: #469, the C10 same-session wording, the shared orb package in the Swift CI matrix and box 549's wording ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-35-interface-leftovers.md)); #470, diagnostics only for the hosted `WindowVisibilityTests` timing failure ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-35-window-visibility-diagnostics.md)). Claim #466 on `main` ([log](../roadmap-log/2026-12-07-interface-leftovers-claim.md)). Detail in the rows.
- 2026-12-07 (daily batch 2): WS-44 and WS-45, merged into `next`: #464, the plain designed voice refuses an empty result so the Kokoro fallback runs, and the Full Isolation tests run under `pytest tests/unit` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-44-designed-empty-result.md)); #467 and #464, the two WS-45 log headers, which turn `next`'s `allowlist` job green ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-45-log-front-matter.md)).
- 2026-12-07 (daily batch 2): WS-07, WS-39 and WS-43: claim #465 on `main` ([log](../roadmap-log/2026-12-07-voice-programme-claims.md)); WS-07's guard audit listing #471 merged into `next`, synthetic fixtures only ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-07-guard-audit-events.md)). WS-27 and WS-13: the "selected" voice wording #463 on `main` ([log](../roadmap-log/2026-12-07-plan-wording-selected-voice.md)).
- 2026-12-08 (daily batch): WS-44: claim #474 on `main` moves §10.9 package 4 to Claude and gives Claude §10.4 rows 10 and 11 ([log](../roadmap-log/2026-12-08-ws-44-take-all-claim.md)); `scripts/tts_ab.py` #476 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-44-tts-ab.md)). WS-42: Codex's claim #479 for package 2's local acknowledgement ([log](../roadmap-log/2026-12-07-ws-42-codex-local-ack-claim.md)).
- 2026-12-08 (daily batch): merged into `next`: WS-43 mid-stream failure order #477 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-43-midstream-failure-order.md)); WS-39 tone guardrails #478 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-39-tone-guardrails.md)); WS-07 guard audit review fixes #481 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-08-ws-07-guard-audit-review-fixes.md)); WS-17 roadmap view under a composed layout #472 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-17-roadmap-composed-routing.md)); WS-35 visibility trace on every run #480 ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-35-window-visibility-trace.md)). Detail in the rows.
