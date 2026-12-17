---
date: 2026-12-16
system: codex
rows: [WS-44]
prs: [546]
---
# Native hearing evaluation support

On the local path the natural quiet verdict starts a monotonic clock before
speaker verification and recognition. Only a matching foreground response
and its own nonempty synthesis audio can finish it. Push-to-talk release,
unrelated utterances and invalidated captures do not supply samples. With
acknowledgements off the existing vad_stop parser reads the result. With
acknowledgements enabled a separate response_audio line avoids substituting
the answer for the earlier acknowledgement. Neither measures playback or
the silence preceding the verdict. Hold comparisons until the same endpoint
and acknowledgement settings have a matched baseline and coverage check.

Seven synthetic tests passed in test_local_hearing.py with the native_entry,
native_timing and native_vad filters, including real SDK context handling
with in-memory synthesis. No model or microphone was used. Codex still needs
to check development coverage after the deployment hold. Installed testing
and the release decision remain with Larry.

## Sealed slot adapter

The WS-44 test adapter in tests/evals/local_hearing_replay.py accepts one
scheduled Nano trial. It requires the controller's explicit reservation and
a network denial check before reading input. It validates inventory identity,
distribution and the selected source and segment hashes. It replays the
original synthetic audio with a 512 ms quiet lead and three seconds of
trailing silence through the ordered native serializer, listener and routing
gate. It returns opaque IDs, counts, endpoint sample positions and decoder
timings only. Cold offline replay does not cover the physical client, speaker
identity, concurrent speech, task effects or playback.

41 tests passed across test_local_hearing.py and test_local_hearing_replay.py
with synthetic inputs, including rejected reservations, changed and linked
files, silence, private misrouting, worker failure and cancellation. The seal
stayed closed. No final trial, model run, host network change or deployment.

Codex must integrate the WS-27 controller on its own branch when coordination
permits. At this check #541 lacks nine main commits and this session excludes
merges. Require an independently frozen oracle and condition manifests,
an authorized budget and atomic trial ledger, split and byte verification,
and isolation controls before any final trial. Refresh prior candidate
receipts after the head change. The adapter does not grant authorization.
