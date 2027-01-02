# ROADMAP.md history archive — 2027-01-02

History moved out of `ROADMAP.md` on 2027-01-02 by the daily batch (`AGENTS.md`, *Status records and the daily batch*, item 6), to keep the roadmap reader's snapshot under its 1 MiB limit. Source: `ROADMAP.md` at `origin/main` commit `ea94ce9e`. Each entry below is moved verbatim from a row's Status line; the heading above it names the row and the line at that commit. Each paragraph is one dated entry. Links are relative to the repository root, as they were in `ROADMAP.md`. These entries are history, not current status: §2 and the live gates in `ROADMAP.md` are authoritative.

## From ROADMAP.md WS-44 Status line, older entries (line 159 at ea94ce9e)

11-29, merged into `next`: item F #432 (`3c6c64d`): `JARVIS_VAD_STOP_SECS` (default 2.5, 0.3 to 5.0) feeds Silero's `stop_secs`, plus a `TURN vad_stop->first_audio` line and `scripts/latency_probe.py --metric vad_stop` (evidence only, no pass line); the unit suite could not be collected in the cloud and there is no Mac run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws-44-vad-stop-setting.md)); item E #434 (`baa9de0`): Kokoro as its own localhost process (`services/mortimer-speech/`, `127.0.0.1:7863`) behind `JARVIS_TTS_PROVIDER` (`elevenlabs` default, `kokoro`), `JARVIS_LOCAL_TTS_VOICE` required under kokoro, an optional `com.mortimer.speech` launchd job; the model was never loaded, no Mac run, no voice chosen; rollback: unset `JARVIS_TTS_PROVIDER` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-29-ws-44-local-speech-service.md)).

11-30, merged into `next`: a ring on the orb showing whether hearing, thinking and voice run locally or in the cloud, #442 (`ddffee8`): `jarvis/bot/route_status.py` and one `voice/routes` message on connect; the app half (`VoiceRouteRing.swift`, the route line and the hover detail) is filed under WS-37. Python tests pass in the cloud; no Swift compiled or run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws-44-local-cloud-ring.md)).

12-01, merged into `next`: a locally designed jarvis-like voice behind `JARVIS_TTS_PROVIDER=designed` (off), #450 (`a7a14fe`). After the terms check Larry chose "Let's emulate" over cloning: Qwen3-TTS designs a reference clip from a written description on the Mac and speaks through the speech service, Kokoro is the per-sentence fallback, and no ElevenLabs audio is model input. Nothing ran on a Mac and the provider is on nowhere; its §3 reservations (`designed`, `MORTIMER_SPEECH_DESIGNED_DIR`) are on `next` only ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws-44-designed-voice.md)).

12-03, merged into `next`: Codex's opt-in Full Isolation output effect for a designed voice, #456 (`e3317a0`): the pinned local DPDFNet8 model, a continuous +100-cent Core Audio pitch and the selected tone filters, used only when a voice manifest asks for it. Codex's log reports an Apple silicon Mac run with local assets: first PCM 1009 ms after warm-up on the first request, then 415 and 412 ms; cancel after the first client frame stopped the worker in 177 ms; an unavailable designed voice returned 503 and Daniel answered the retry. PCM timings are not acoustic latency and not an acceptance result; the deployed voice, bot and apps were not changed ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-02-ws-44-full-isolation-service.md)).

12-06: Codex's claim for the blind listening script (closure plan §10.9 package 4), #459, merged into `main` (`19f1e6d`); not built ([log](docs/roadmap-log/2026-12-05-ws-44-tts-ab-claim.md)).

12-07, merged into `next`: #458 (`7664618`): with Full Isolation on, an empty model result now answers 503 with no effect tail, so the bot's existing fallback is chosen, where it had answered 200 with a 9,600-byte silent tail. Fake model and effect objects only: 13 of 13 contained tests and a 71-test focused set passed; no real Qwen, native-pitch or Mac run; the ordinary designed-voice branch and Kokoro were left unchanged ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-05-ws-44-empty-source-fallback.md)).

12-07, merged into `next`: #464 (`a702f8e`): on the plain designed voice (no output effect) an empty model result had become a zero-length chunk, so the bot got 200 with no audio, spoke nothing and never asked for the Kokoro voice. A zero-length result is now skipped; the service answers 500 and the bot's existing retry falls back. Six tests, one with the bot's own speech client against the service; five of them fail without the change. The Full Isolation tests in `services/mortimer-speech/` now also run under `pytest tests/unit`. Fake model objects only; no Mac run or real model ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-44-designed-empty-result.md)).

12-07: #476 merged into `next`: `scripts/tts_ab.py`, a blind listening test for two or more sources (local speech service voices or folders of WAVs), with shuffled clip names, a separate answer key, and a reveal that waits until every clip is scored. No ElevenLabs source. The 8 built-in sentences are stand-ins; pass the real ones with `--sentences`. 53 tests; a dry run used synthetic audio, not speech ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-44-tts-ab.md)).

12-09: #489 merged into `next` (`c00a810`): `scripts/tts_ab.py` review fixes: runs are staged then moved into `--out`, and folder clips are rewritten without tags; real speech service and Mac not run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-08-ws-44-tts-ab-review-fixes.md)).

12-09: #490 merged into `next` (`69355ea`): ElevenLabs is removed and speech is local only, with `kokoro` the default provider and `bm_daniel` the default voice; no Mac, real speech service or audio ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-44-remove-elevenlabs.md)).

12-10: #504 merged into `next` (`ce53bb4`): `scripts/tts_ab.py` names a voice's `failed` state in its final error and leaves a signal ignored at start (`nohup`) ignored; real speech service and macOS signals not tested ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-44-tts-ab-signal-health.md)).

12-16: #507 merged into `next` (`aa4393e`): all voice switches queue on one `VoiceSwitcher` lock, a `set_voice` tool switch sends `voice/current`, and local speech gets zero-price rows; no Mac or audio ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-44-voice-switch-followup.md)).

12-16: #516 merged into `next` (`714a5ea`): Codex's follow-up to #507: a caller cancelled twice keeps the switch lock until the settings push finishes; live audio and app picker acceptance remain separate ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-44-repeated-cancellation.md)).

12-17: #546 merged into `next` (`4228210`): Codex's opt-in on-device transcription, negotiated by app and bot before microphone delivery; installed qualification and Larry's activation decision remain open ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-44-local-hearing.md)).

12-17, also in #546: local-path timing from the natural quiet verdict to the matching response's own synthesis audio, plus a sealed adapter for one Nano trial; no final trial or model run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-44-native-timing.md)).

## From ROADMAP.md WS-40 Status line, older entries (line 314 at ea94ce9e)

11-30: the council seats subscription models, #436 (`1e52967`): Claude subscription first, Codex when its gates are set, else the profile's API endpoint, and tier 1 tops up a thin proposer tier ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-council-on-subscriptions.md)); a Kimi Code CLI subscription route for the council behind two gates, #438 (`9e94660`), never run against a real Kimi binary ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-kimi-council-subscription.md)); the reviewed-fixture pin refreshed for it on Larry's "Update the pin", #439 (`adce505`) ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws40-kimi-pin-refresh.md)). None of it proved on the Mac.

12-17: #526 merged into `next` (`983e82f`): the text supervisor can use the Claude subscription tool client in explicitly approved direct mode, opt-in; three live tests passed on the Mac ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-40-text-tools.md)).

12-17: claim #530 on `main` (`bd480f6`): Codex can submit a separate WS-40 change to `next`, with an offline route inventory and regression cases proving refusals before transport ([log](docs/roadmap-log/2026-12-16-ws17-ws40-release-claim.md)).

12-17: #537 merged into `next` (`20430c6`): routing rejects paid fallback profiles before credential or catalog lookup, and the inventory classified 34 of 34 model call sites; provider overages are not verified ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws40-subscription-enforcement.md)).

12-17: claim #538 on `main` (`b362b7e`): amends the #530 scope to cover two values #537 changed in the synthetic creator bridge integration fixture ([log](docs/roadmap-log/2026-12-16-ws40-fixture-claim.md)).

## From ROADMAP.md WS-39 Status line, older entries (line 332 at ea94ce9e)

12-07: claim #465 on `main` (`eaa7dd2`) names `claude/ws39-tone-guardrails-20261207` into `next`; nothing built yet ([log](docs/roadmap-log/2026-12-07-voice-programme-claims.md)).

12-07: #478 merged into `next`: the playful tone now excludes approvals, status reports about Mortimer's own systems, privacy and sensitive information, and says a relayed `[system]` note plainly (ROADMAP §5.1: "fixed approval, error/status and privacy semantics prevail"). `TONE_PLAYFUL` only; the Supervisor prompt hash pinned in `test_orchestration_prompt.py` is re-pinned for this deliberate edit. 160 tests pass; no model was called, so how the model behaves under the new wording is untested ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-39-tone-guardrails.md)).

12-09: #485 merged into `next` (`fc11e29`): the `TONE_PLAYFUL` line on `[system]` notes now covers only a key, service or model problem, an approval or a refusal; no model was called ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-08-ws-39-system-note-scope.md)).

12-09: #492 merged into `main` (`71a8e7d`): Codex owns WS-39; Larry rated sixteen simulated scenarios 5/5 and the log sets 22 acceptance criteria; live acceptance is pending ([log](docs/roadmap-log/2026-12-09-ws-39-personality-acceptance-handoff.md)).

12-09: #493 merged into `next` (`f4e81a1`): Codex's Mac preflight found the candidate accepts protected classifications on the external subscription route with retained memory in the prompt; deployment and live trials went on hold ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-39-codex-mac-preflight.md)).

12-09: #498 merged into `next` (`1fce156`), CX-34: the sandbox and its test pin the status-provider fixture's reviewed bytes and the local acknowledgement wiring test binds fixtures by assignment; deployment remains open ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-39-codex-release-gates.md)).

12-09: #499 merged into `next` (`b6a62fb`): on the Mac the native startup pipeline refused even a public greeting with a fresh synthetic database; Codex held deployment ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-39-codex-startup-availability.md)).

12-09: Codex's claim #500 on `main` (`778527c`) registers the isolated memory-free personality trial (CX-35), which cannot establish ordinary-session availability or acceptance of real tool actions ([log](docs/roadmap-log/2026-12-09-ws-39-codex-memory-free-claim.md)).

## From ROADMAP.md WS-37 Status line, older entries (line 350 at ea94ce9e)

11-24: the carousel follow glow is off by default, #418 merged into `next` (`e1a4131`), after Larry's Mac measured it at about 4x today's card (`JARVIS_CAROUSEL_FOLLOW_GLOW=1` turns it on; the frame-time test now gates the shipped card) ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-24-ws-37-follow-glow-off-by-default.md)); the glow redrawn with a fixed rim and a moving masked spot, #420 merged into `next` (`e3bb403`), measured on Larry's Mac at 0.773/0.837 ms p50/p95 against today's card at 0.898/1.008, still off by default ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-24-ws-37-follow-glow-masked-spots.md)).

11-26: Phase 3 merged into `next` via #425 (`d91a667`, with WS-38 1A): the orb centred on an empty stage and moving aside in one 200 ms transition (a cut under Reduce Motion, while the pointer is held or text is edited, and whenever something needs the user), Inspect opening to the current run with History collapsed, and the transcript capped at a 680 pt reading width. CI was its first build; three new tests failed there and were fixed. VoiceOver does not get a row's time. Nothing seen on the Mac ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-20-ws-37-interface-cleanup-phase3.md)).

11-30: the app half of WS-44's #442 (`ddffee8`): a static three-arc ring on the orb for hearing, thinking and voice (local, cloud or not reported), the route summary under the orb for 6 seconds on connect and the provider line on hover; no Swift compiled or run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-11-30-ws-44-local-cloud-ring.md)).

12-07: claim #466 on `main` (`a5ba9de`) for the leftovers ([log](docs/roadmap-log/2026-12-07-interface-leftovers-claim.md)). #468 merged into `next` (`3bfd19c`): a transcript row offers its time to VoiceOver as custom content named "Time" (the same string hover shows); the orb's hold uses the named 350 ms constant; two stale comments corrected; three new tests. Not compiled in the session; CI's Swift jobs are the first build ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-37-interface-leftovers.md)).

12-07: #473 merged into `next`, tests only: `ComposerStagingTests` (11: paste, choose and drop each stage an item through `AttachmentIntake`) and `OrbMicPressTests` (1: the orb's accessibility press toggles the microphone). Not compiled in the session; CI is the first run ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-37-phase2-tests.md)).

## From ROADMAP.md WS-17 Status line, older entries (line 501 at ea94ce9e)

12-07: claim #466 on `main` (`a5ba9de`) gives `claude` the roadmap result's routing under composed answers ([log](docs/roadmap-log/2026-12-07-interface-leftovers-claim.md)). Measured before any code: the gap is latent, not live. On `next` `7664618` the real composer falls back on the repository's own `ROADMAP.md` (746,822-byte expanded snapshot, carried twice, over the 1,200 KiB display ceiling), so the payload has no layout and `RoadmapView` is used. A smaller roadmap would take the plain-list path; no test covers that case.

12-07: #472 merged into `next`: the result pane keeps the interactive `RoadmapView` (provenance, Refresh, filters) when the composer attaches a layout holding only a header and a roadmap block, through one predicate the pane's five layout checks read. 5 Swift and 2 Python tests; no Swift compiled in the session, and nothing seen on a running build ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-17-roadmap-composed-routing.md)).

12-17: claim #530 on `main` (`bd480f6`, `codex/ws17-ws40-deploy-billing-claim-20261216`): Codex can submit a separate WS-17 change to `next`, with tests for concurrent entry, workspace ownership, incomplete results and skipped cases ([log](docs/roadmap-log/2026-12-16-ws17-ws40-release-claim.md)).

12-17: #535 merged into `next` (`6eadd49`): deployment, held deployment and restoration take one atomic lease, and logs that include skips cannot authorize installation; a fresh operator run was still pending ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws17-deploy-verification.md)).

## From ROADMAP.md WS-13 Status line, older entries (line 546 at ea94ce9e)

11-28: #428 merged into `main` (`2fa5c3d`), documentation only: plan §R.0g, revision 9: the `brief` card shows labelled sections in a fixed order, only those enabled, with a host-owned control to the WS-27 dashboard in place of a link, and mail never reaches the dashboard; Larry chose the section order on 11-28 ("All defaults"). D1–D9 and the R.10 contracts unchanged; implementation unclaimed ([log](docs/roadmap-log/2026-11-27-ws-13-sectioned-brief.md)).

11-30: #440 merged into `main` (`14b0fff`): plan §R.0g says the brief's Bitcoin section opens with WS-27's plain-English summary; documentation only, still behind the joint WS-27/WS-13 claim ([log](docs/roadmap-log/2026-11-30-ws-27-bitcoin-plain-summary.md)).

12-03: #457 merged into `main` (`1bb52eb`), documentation only: plan §R.0g's Bitcoin clause names WS-27's morning price block in place of the labelled last price ([log](docs/roadmap-log/2026-12-03-ws-27-bitcoin-morning-price.md)).

12-07: #461 merged into `main` (`5bff7b9`), documentation only: plan §R.0g.1 adds a "Model Watch — voice and routing" section after Bitcoin and before Problems, shown only for a new qualifying finding, with public evidence kept in a separate report and the combined card still confidential. The `daily_brief` tool is still mail-only; no import, native display or speech of a watch report is verified ([log](docs/roadmap-log/2026-12-06-ws-13-model-watch-brief.md)).

12-07: #463 merged into `main` (`f67e709`): three plan lines from #461 say the "selected" local voice instead of the "accepted" one; documentation only ([log](docs/roadmap-log/2026-12-07-plan-wording-selected-voice.md)).

## From ROADMAP.md WS-05 Status line, older entries (line 740 at ea94ce9e)

12-09: #495 merged into `next` (`0f7c523`): Codex removed Claude's subscription privacy exception (CX-33); a synthetic probe showed 0 client calls for the retained-memory and local-only cases. The SAYGM gate stays open ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-01-codex-claude-routing-repair.md)).

12-09: after #498 (CX-34) merged into `next` (`1fce156`), the native startup pipeline on the Mac refused even a public greeting with a fresh synthetic database; Codex held deployment ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-39-codex-startup-availability.md)).

12-16: #520 merged into `next` (`84a1c5f`): a shadow allowance pools ChatGPT and Codex estimates and blocks new holds on stale or conflicting evidence; no trusted snapshot source or durable accounting yet ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-05-allowance.md)).

12-16: #524 merged into `next` (`12a2674`): the new `reserve_activity` path requires public input, verified eligibility and Standard subscription billing; synthetic only, it cannot establish a real account's entitlement ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-05-activity.md)).

12-17: #528 merged into `next` (`3bd67c8`), tests and frozen fixtures only: the public parent is exercised on a clean checkout and the prior eleven skipped identities all passed; no deployment or live pilot acceptance ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-05-ws-06-portable-tests.md)).

12-17: #529 merged into `next` (`0d8449b`), tests only: after seven public-parent cases failed on Linux, the test now opens the original publisher under a private temporary root; the log records no hosted rerun ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-05-ci-receipts.md)).

## From ROADMAP.md WS-01 Status line, older entries (line 786 at ea94ce9e)

12-09: Codex's claim #494 on `main` (`658b53b`), CX-33: Larry assigned the shared external routing repair to Codex; acceptance requires zero external client calls for confidential retained memory and local-only input ([log](docs/roadmap-log/2026-12-09-ws-01-codex-privacy-repair-claim.md)).

12-09: #495 merged into `next` (`0f7c523`), CX-33: Claude's subscription privacy exception is removed; on a synthetic probe the public, retained-memory and local-only cases invoked the recording client 1, 0 and 0 times ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-01-codex-claude-routing-repair.md)).

12-10: Codex's claim #502 on `main` (`b332e88`), CX-36: Larry authorized the ordinary-voice follow-up; acceptance requires the ordinary app path to answer on a Mac with retained memory ([log](docs/roadmap-log/2026-12-09-ws-01-codex-ordinary-voice-claim.md)).

12-10: #505 merged into `next` (`37f221a`), CX-36: an ordinary session's prompt omits the saved name, location, timezone and memory snapshot, and unrecognized wording gets a fixed local response; free-form public requests are unverified ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-09-ws-01-codex-ordinary-voice.md)).

## From ROADMAP.md WS-07 Status line, older entries (line 999 at ea94ce9e)

12-07: claim #465 on `main` (`eaa7dd2`) names `claude/ws07-guard-audit-20261207` ([log](docs/roadmap-log/2026-12-07-voice-programme-claims.md)). #471 merged into `next` (`30ba5f8`): `scripts/voice_guard_audit.py` gains `--events` (one line per guard event with its time, action, kind and the mode in force), `--reconcile` (guard events separated from startup-setting and other `reply_guard` lines, with a total that should equal `grep -c reply_guard`) and `--json`. Without a flag its output is byte-for-byte unchanged. 24 new tests on synthetic fixtures; no real log or database was read and the guard mode was not changed ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-07-ws-07-guard-audit-events.md)).

12-08: #481 merged into `next`: the guard audit's review fixes, which #471 merged without. The listing and reconciliation read lines split on `\n` only, so a bare carriage return no longer shifts line numbers or breaks the match with `grep -c reply_guard`; only known values are echoed; an event whose action the announced mode cannot produce is flagged `!mode`; and the help text no longer says "writes nothing" (opening the WAL database read-only can leave `-shm` and `-wal` files; nothing is modified). Default output unchanged; 37 tests in the audit file; an independent review approved with nits ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-08-ws-07-guard-audit-review-fixes.md)).

12-09: #488 merged into `next` (`4679da1`): `scripts/voice_guard_audit.py` percent-escapes the database path, so a `#` or `?` in it no longer defeats the read-only open; a WAL database in a directory the user cannot write is not checked ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-08-ws-07-audit-readonly-uri.md)).

## From ROADMAP.md WS-27 Status line, older entries (line 2110 at ea94ce9e)

11-28, plan §3.4 amended, documentation only: #426 merged into `main` (`1a38ecc`): a backtest of the recovery rule over full Coin Metrics `PriceUSD` history with no look-ahead, per-bear counts and sample size (never odds) and a frozen rule; a 4-year-average context line; a live price layer (Kraken, Coinbase fallback, polled every 30 seconds only while the workspace is on screen, never fed into the calculator); and Daily Brief progress, history and last-price lines ([log](docs/roadmap-log/2026-11-26-ws-27-bitcoin-backtest-live-price-brief.md)); #427 merged into `main` (`08736d3`): a three-chart dashboard with reference bands that are never inputs, "days like today" and "levels to watch" brief lines, and a Bull/Bear trend regime label after seven closes, each with a self-check fixture; Larry chose every proposed default on 11-28 ("All defaults"), now recorded as decided, and halving markers were added ([log](docs/roadmap-log/2026-11-27-ws-27-bitcoin-dashboard-bands.md)). Nothing built.

11-30: #440 merged into `main` (`14b0fff`): plan §3.4 gains a plain-English summary that opens the brief's Bitcoin section (one headline, five bullets, one closing line; daily fix only), documentation only ([log](docs/roadmap-log/2026-11-30-ws-27-bitcoin-plain-summary.md)). Claims on `main`, no logs: #441 (foundation), #444 (chart and adapter), #448 (authenticated chart delivery), #449 (chart rendering without making the card shareable). Merged into `next`: the Option 2 foundation #443 (`9928bde`, 11-30): the daily calculator and historical replay over a checksum-gated Coin Metrics snapshot (5,980 daily labels through 2026-11-30; the data files stay private outside git), 11 tests ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws27-bitcoin-foundation.md)); the chart renderer and result adapter #447 (`b03c2d5`, 12-01): a chart-first card with a text fallback and "No fresh call" without fresh data, 27 tests on the Mac, nothing routed to models or enabled ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws27-bitcoin-chart-adapter.md)). Not registered, enabled or deployed.

12-07: #461 merged into `main` (`5bff7b9`), documentation only: planned Model Watch sandbox test coverage in this row and plan §3.2.1, reusing phases P1, P2 and P5 and the existing voice evaluation protocol and local-model runbook. Planned requirements only: no test was run and no result is recorded ([log](docs/roadmap-log/2026-12-07-ws-27-model-watch-testing.md)).

12-07: #463 merged into `main` (`f67e709`): three plan lines from #461 say the "selected" local voice instead of the "accepted" one; documentation only ([log](docs/roadmap-log/2026-12-07-plan-wording-selected-voice.md)).

12-16: #522 merged into `next` (`5359531`): 20 synthetic development prompts, inventory separation checks and a deterministic paired trial schedule; no held-out material, audio or model was acquired or executed ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-asr-fixtures.md)).

12-17: #536 merged into `next` (`6bfc8d1`): pinned Whisper large-v3-turbo, network-denied on the M5 Mac, matched six of eleven transcripts exactly and silence produced “Thank you.”; no microphone input ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-local-asr-dev.md)).

12-17: #541 merged into `next` (`788e1cd`): four recognizers ran offline on synthetic audio; at −36 dB all four dropped a private lead-in; decision: retain the installed route; final inventory unused ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-local-asr-qualification.md)).

12-17: #541 also carries the offline paired-trial controller `tests/evals/local_asr_paired.py`: a locked ledger records each reservation before decoding; no held-out inference ran, and an isolated host and Larry's final dispatch remain open ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-17-ws-27-paired-asr.md)).

12-17: #544 merged into `next` (`852b261`): in an offline screen on ten invented exchanges no local memory candidate scored above 6/10 exact; the log says to keep all three disabled ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-codex-private-memory-eval.md)).
