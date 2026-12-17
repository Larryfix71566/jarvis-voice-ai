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
