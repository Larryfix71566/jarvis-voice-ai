---
date: 2026-12-29
system: codex
rows: [WS-44]
prs: []
---

# WS-44: Reject stale local finals throughout the hearing session

This PR on `codex/ws44-final-turn-20261228` targets `next`.

Retain opaque final timestamps across utterances and cancellation for the life of the local hearing instance. Bound each timestamp to the 128-character foreground identity limit. The set grows by one identity per accepted turn and stores no transcript. Reserve before downstream delivery. A new session starts empty. Endpoint timing, speaker checks and local JARVIS audio stay unchanged.

The old cache allowed a replay after 64 intervening finals. A local synthetic run with SDK stand-ins and the merged ForegroundRequests hooks produced 132 distinct request IDs for 132 turns, including replays after 63, 64, 65 and 130 other turns. Concurrent duplicates, cancellation, late decode and speaker rejection passed. The added cases exercise the same boundary in CI.

Next, rerun on merged next after the independent WS-32 size repair under #605. Physical microphone, cancellation and voice acceptance remain with Larry.
