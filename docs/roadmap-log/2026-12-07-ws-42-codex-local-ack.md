---
date: 2026-12-07
system: codex
rows: [WS-42]
prs: [479]
---

## Accepted-turn local acknowledgement

The WS-42 package 2 implementation follows design §9b. Enable with `JARVIS_LOCAL_ACK_ENABLED=1` in a session using a Mac-local synthesis endpoint. Queue one fixed sentence for a newly accepted spoken foreground request. Turn identity comes from the user aggregator after the input gates. Background routing proceeds through the existing voice and tool handlers.

Mac validation covered 179 tests across the acknowledgement, foreground identity, subscription voice streaming and failure handling, local speech, pipeline construction and orchestration wiring. Buffered and streamed synthetic tool replies each produced one acknowledgement synthesis call. An interruption stopped an active synthesis while using the queued pipeline. An isolated run with real loopback Kokoro (`bm_daniel`) produced non-silent audio 1.944 seconds after synthetic input was submitted and received exactly one synthesis call. The injected provider and synthetic input did not use a subscription or microphone.

Larry merges the feature PR into next. After deployment and opt-in, verify speaker timing, microphone barge-in and a second request on the running Mac with streaming on and off. Prior deployment evidence does not establish these live checks.
