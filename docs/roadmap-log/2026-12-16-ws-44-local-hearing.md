---
date: 2026-12-16
system: codex
rows: [WS-44]
prs: []
---
# WS-44 · Opt-in on-device transcription

Codex, Larry's Mac hearing implementation session, 2026-12-16. Based on
`next` at `20430c6a` with the main claim from #545. The comparison in
#541 at `5aeb0b7c` informed the Nano candidate. Model adoption and the
installed release decision remain open.

## What changed

The native app and bot negotiate local hearing before microphone delivery.
The native path binds to 127.0.0.1, suppresses wake capture, distinguishes
push-to-talk release from mute and resets incomplete audio. The worker
checks its pinned snapshot, dependency versions and macOS network denial.
A worker failure revokes readiness. The existing source classifier still
decides which finals can reach reasoning. No Deepgram client or speech
usage row is created for local sessions. The isolated environment and assets
were staged separately on the chosen Mac. Production and defaults are unchanged.

## Evidence

- Non-live Python run during development passed 10,260 tests with 134 skipped
  and 583 passing subtests. After the final changes the focused suite passed
  201 tests including 20 local hearing cases. All 13 sub-agent evals passed.
  Ruff F and the recorded latency-budget fixture passed.
- JarvisKit passed 277 tests. Its opt-in model test skipped in the ordinary
  suite and passed separately with staged assets. The Mac host built and
  nine orb and Space control checks passed.
- The loopback test in `tests/evals/local_hearing_loopback.py` used native
  URLSession, synthetic PCM, the bot WebSocket entry, Silero and Nano.
  It observed readiness, one eligible greeting, one refusal, revocation on
  forced worker exit and success of a typed client message. The test session
  replaced downstream services. The separate SDK test exercised two
  consecutive finals through the ordinary gate and aggregator.
- In 33 synthetic stream replays, only the three public controls emitted a
  conversation frame. All 22 private speech cases were withheld. The two
  incomplete onsets and silence emitted none. A 1.2 s endpoint initially
  split a quiet aside, and the stop preview and final initially interrupted
  twice. The corrected run kept both 850 ms and two-second London pauses
  together, preserved the timer correction and interrupted once. The local
  endpoint respects the 2.5 s default with a 1.6 s minimum. These are
  synthetic controls, not an installed latency or confidentiality guarantee.

## Next actor

WS-27 and WS-43/44 should qualify the installed candidate under enhancement
plan §3.5, including held-out quality, device and echo behavior, microphone
and playback timing, combined load, verified outbound traffic observation,
restart, recovery and the three-day run. Wake is disabled in this candidate.
Larry decides activation after that evidence. Keep local mode selected for
recovery and offer typing. No WS-29 acceptance item was closed by this work.
