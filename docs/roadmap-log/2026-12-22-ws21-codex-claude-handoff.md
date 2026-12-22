---
date: 2026-12-22
system: codex
rows: [WS-21]
prs: [555, 556, 558, 560]
---

# WS-21 · Codex handoff to Claude for installed radar acceptance

**Resume with Mac release verification.** Claude's [#560](https://github.com/Larryfix71566/jarvis-voice-ai/pull/560) already repaired the two deployment fixtures. The open question is whether the complete release passes on Larry's Mac and the installed app actually shows the radar it confirms.

## Starting point checked December 22 at 09:39 EST

- GitHub `main` was `f7733e8f`. GitHub [next at d9c1715d](https://github.com/Larryfix71566/jarvis-voice-ai/commit/d9c1715d53a11e770643a9b49ec3b3924774408e) included both the display fix (#556, `972826ab`) and #560.
- The Mac checkout at `~/jarvis-voice-ai-clean` and its built app's `MortimerSourceRevision` still identified `20430c6a`. Verify the running executable separately. Check the latest deployment log before deciding whether a new run is needed.
- Read [ROADMAP on main](https://github.com/Larryfix71566/jarvis-voice-ai/blob/main/ROADMAP.md) §§0, 2 and 4, `CLAUDE.md` and `AGENTS.md`. [#558](https://github.com/Larryfix71566/jarvis-voice-ai/pull/558) assigned installed acceptance and its evidence to Claude. Larry handles physical actions, PR merges and sign-off.
- Under CX-42, use `claude/ws21-installed-acceptance-20261221` from `origin/next` and refresh from `origin/next` before the PR. This assignment covers `docs/acceptance/supporting-display/**` and its own dated log. Keep the 48 billing and routing conflicts separate under WS-40. Do not merge `next` into `main` or resolve unrelated conflicts here.

## Evidence already available

- [Display recovery log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/972826ab95dd068779d4751cc9560385a086a2a6/docs/roadmap-log/2026-12-21-ws21-display-recovery.md) — the repair passed 17/17 physical display fixture checks on the matching tree. The synthetic weather card and window geometry did not establish live radar, spoken confirmation or installed recovery during transfer.
- The December 21 release of `972826ab` stopped before installation. JarvisKit reported 278 tests, zero failures and one skipped `testSyntheticHearingLoopback`. The clean test environment lacked its local server and fixtures. The text-only supervisor fixture also rejected an empty Deepgram key under the default cloud hearing validator.
- Codex verified all 12 pinned Nano files, installed 48 offline dependencies and ran the real network-denied worker with synthetic audio. The isolated case passed in 13.022 seconds and emitted `PASS ready public private revoked typed`. Separately, 120 deployment tests and 23 hearing integration tests passed on the earlier candidate.
- [Claude's release repair log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/d9c1715d53a11e770643a9b49ec3b3924774408e/docs/roadmap-log/2026-12-21-ws17-deploy-hearing-gate.md) — #560 runs the real server with the full JarvisKit suite and selects local hearing only for the text-only supervisor fixture. Require exactly one hearing pass and one complete five-event record. Earlier standalone results cannot satisfy the release gate.

## Mac release procedure

1. Refresh the remote references through the permitted workflow. Compare the current `next` SHA with the installed checkout, app plist, running process and last successful receipt. If already deployed, verify health and continue with acceptance.
2. For a pending release, use the established enhanced-build procedure for the exact verified `next` revision. The stock `scripts/deploy_main.sh` at #560 targets `origin/main`. Have Larry run the approved enhanced launcher based on the **updated** script. The old December 21 launcher predates #560. Stop on a target mismatch or missing prerequisite. Preserve the full suite, isolation, no-skips rule, hold, backup, rollback and health checks. Never edit production manually.
3. Recheck the temporary assets below and the pinned Claude CLI, signed-in subscription, disabled usage credits, exact tool menu and matching receipt. Use the release verifier's documented live prerequisites. Do not copy secrets, receipts, private logs or production data into Git.
4. After the gate passes, report the deployed and running revisions, service health, actual model and route, personality, transcription and voice settings. Preserve existing routing, privacy and local Jarvis output (Kokoro `bm_daniel`). Nano is authorized only for synthetic testing. Do not activate it as the installed recognizer.
5. Larry authorized at most **five connected minutes total** of metered Deepgram for this live radar test. Codex used zero. Check for any later usage before connecting. Start only with Larry ready and a reliable disconnect control. Track cumulative time across reconnects and disconnect before the limit, including while awaiting physical actions. No other paid APIs or paid fallback.

## Live checks with Larry

Keep the Samsung connected until the relevant transfer is ready. Confirm the Mac is unlocked, the console is responsive and the Samsung is a distinct, connected destination. Use the [supporting display plan](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/plans/MORTIMER_SUPPORTING_DISPLAY_TRANSFER_PLAN.md) §§4–5 and the current WS-21 checklist.

- [ ] Send existing weather radar by voice and by pointer. Verify populated, usable radar on the intended Samsung, retained pins and controls, and Conversation on the built-in display. Success speech must follow actual presentation and placement.
- [ ] Repeat the same transfer. Confirm an accurate “already showing” reply, the same result and window, no duplicate fetch, and no stale notice.
- [ ] Compare requested and published inventory with the actual screen, content and result after transfer, reuse and closure. Check valid supersession and explicit destination selection.
- [ ] Ask Larry to unplug only when an in-flight transfer can be observed. Verify truthful failure and recovery, no empty leftover window, no stale locator and no reversal of a newer success. If the event missed the confirmation interval, leave that case open.
- [ ] While disconnected, ask for the external display. Expect an unavailable response and no window. Confirm safe refusals for stale, closed, protected or invalid targets using approved fixtures. Reconnect, verify recovery and end the voice session.

Record what was observed for each item with revision, timestamps, sanitized evidence, remaining time and next actor. Distinguish fixture results from installed evidence. If blocked, capture the first concrete failure and stay within the assigned scope.

## Mac-only references

These paths may expire. Verify locally before use. They are not checked into Git.

- `HEARING_TEST_ASSETS=/private/tmp/mortimer-ws21-release.chMcvlo2/hearing` with `nano/` and `nano-env/bin/python`. See `services/mortimer-hearing/README.md` on `next`.
- `JARVIS_CLAUDE_SUBSCRIPTION_COMMAND=$HOME/.mortimer/claude-cli/node_modules/.bin/claude` was version 2.1.291. The temporary `menus/` and `receipts/` directories were siblings of `hearing/`. Validate them again before use.
- `~/MortimerRollback/logs/deploy-main-20261221-202251.log` and `~/MortimerRollback/logs/deploy-jarviskit-20261221-202251.txt` document the previous stop.
- Under `~/Documents/Codex/2026-09-09/can/outputs/mortimer-2026-12-21/`, see `display-acceptance.md` and `deployment-972826ab/README.md`.
