---
date: 2026-12-28
system: codex
rows: [WS-44]
prs: []
---

# One authorized local request per turn

This PR on `codex/ws44-final-turn-20261228` targets `next` under #601 (CX-47).


## Changes

A local audio buffer is claimed before verification and decode can suspend. A fresh onset or reset permits the next turn. Filter interim and repeated local timestamps at emission, before input hooks and aggregation. Keep only the last 64 final timestamps, with no transcript cache or time window. The first final wins over a later correction with the same timestamp. Distinct turns can repeat the same words. No change to endpoint timing, speaker checks, Apple recognition, LocalFinalStop, providers or JARVIS speech.

## Synthetic evidence

With SDK transport and aggregation inputs simulated, the actual OrdinaryUserAggregator insertion and ForegroundRequests.before_push code bound two different authorized request IDs for one replayed final before the patch. A late correction produced another. Repeating finalize on one active buffer also created two requests. These were synthetic request bindings, not observed live actions. No real tool ran.

After the patch, replay of the same sequence produced one authorized request for the first identity, none for its duplicate or late correction, one for a distinct identical-text turn and only one for the repeated buffer. Three local async regressions passed with Pipecat stand-ins, covering re-entry, rearming, cancellation, late decode and speaker rejection. Eight existing offline probe conditions also passed.

## Remaining

CI runs the added installed-Pipecat chain test through context output and checks bound request IDs. Larry can verify hands-free repeats, cancellation and the selected voice on the Mac after review. No claim of a spontaneous live duplicate or physical acceptance.
