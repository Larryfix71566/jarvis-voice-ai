---
date: 2026-11-29
system: claude
rows: []
prs: []
---
# Row WS-44 (not yet in next ROADMAP.md) item F: turn-end silence window becomes a setting, with a vad_stop latency line

- **Change:** `JARVIS_VAD_STOP_SECS` (default 2.5, validated 0.3 to 5.0, 0.2 and below refused per DEVIATIONS.md D-010) now feeds the Silero VAD `stop_secs`. With it unset nothing changes. `TranscriptObserver` prints `TURN vad_stop->first_audio = <ms>ms` (clock starts at `VADUserStoppedSpeakingFrame`). `scripts/latency_probe.py --metric vad_stop` reports it, evidence only, no pass line. `scripts/vad_gap_clip.sh` rebuilds the D-010 clip with an exact 2.000 s gap.
- **Not run here:** the unit suite cannot collect in the cloud sandbox (no openai, pipecat, pydantic-settings); the Mac check is pending. No pass line is claimed on day 1.
