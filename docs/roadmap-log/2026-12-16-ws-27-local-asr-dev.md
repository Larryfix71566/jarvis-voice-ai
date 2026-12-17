---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: []
---
# WS-27 · First local transcription development run

Implementation dispatch following #532. Roadmap assignment is #533. The new command is `python -m tests.evals.local_asr_dev /path/to/model`. Run on Apple Silicon with mlx-whisper 0.4.3 in a separate environment and the pinned config and weights listed in the module. The launcher starts a macOS sandbox with network access denied. The worker checks denial before loading the local model, renders the clean development phrases with the system voice and includes a silence control.

On the M5 Mac (16 GiB, macOS 27.0.1), Whisper large-v3-turbo transcribed the Portland, Maine weather question and the Paris time question. Six of eleven normalized transcripts matched exactly. Word error rate was 15/81 (18.5%); numeric formatting contributes to this strict score. Silence produced “Thank you.” An exact-match score does not establish slot accuracy, safe silence handling or a production-ready candidate. The probe receives no microphone input and has no path to dispatch tools.

46 focused tests passed, including the existing fixture and cloud-speech checks. The production app still reported source 0d8449b6; its recent session logs showed Deepgram for input, and the local Kokoro service passed its health check. No deployment took place.

Next: compare the reference with the prioritized Nano candidate on the same fixtures, check critical slots and abstention, and test endpointing before evaluating a live adapter. Screening, sealed finalist trials and rollout follow the existing WS-27 decision gates.
