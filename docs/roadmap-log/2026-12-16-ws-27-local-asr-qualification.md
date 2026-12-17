---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: []
---
# Mac transcription qualification

Assignment #539. The offline development harness uses Pipecat 1.4.0 Silero with the bot's 2.5-second stop window and pinned, isolated inference libraries. The four workers consume identical SHA-256-verified PCM segments under macOS network denial. The 20 synthetic development turns include two accent voices, simulated noise, an 850 ms pause, a self-correction, silence and a cut-off utterance. The interruption case supplies speech only. Screens, physical acoustic echo, user identity and audible playback require separate evidence.

| Recognizer | Normalized exact / 20 | Word errors / 103 | First correct two-word preview on “Stop speaking” |
| --- | ---: | ---: | ---: |
| Whisper large-v3-turbo | 12 | 14 | 1.327 s |
| Cohere Transcribe 2 Nano, 4-bit | 13 | 13 | 1.023 s |
| Cohere Transcribe 2, 4-bit | 13 | 13 | 0.795 s |
| Parakeet Ultra, MLX | 13 | 13 | 1.092 s |

A single synthetic interruption reached the final boundary at sample 55,296 of a 16 kHz stream (3.456 seconds). A final-only interruption cannot meet the 1.5-second limit on this clip. The preview experiment uses half a second of input initially and rechecks every quarter-second when the decoder is available. Preview timing is simulated input availability plus measured decode time. It does not measure playback stopping, complete an interrupting turn, or authorize actions. Silence generated zero segments and zero inference calls. Each of the other 19 clips generated one segment. Strict WER counts spoken digits rendered as numerals. Whisper misheard York in noise; every other candidate changed Mira Chen to Mirachan. The recognizers emitted text for the cut-off timer. Exact transcription alone is insufficient to authorize creating a timer.

The live checkout at inspection was 0d8449b6. The normal native transport sends PCM to the configured bot URL; force-WebRTC negotiates a peer, and the wake monitor can receive processed capture. The bot constructs Deepgram Flux, and selected speech output was local Kokoro/Daniel. No local listening mode has been installed. Production speaker capture was configured false. The network-deny measurement covers the offline workers, not the production app or its descendants. VoxNexus INT8 returned HTTP 401 GatedRepo; the Mac had no Hugging Face access token. No paid reference was invoked.

Reproduce from the repository root on Apple Silicon with separately provisioned pinned model directories. Use the bot environment for `prepare`, mlx-whisper 0.4.3 for Whisper and mlx-audio 0.6.12 with MLX 0.32.5 for the other three. The model manifests identify the assets and revisions. Parakeet Ultra is Moondream's model, distributed under CC BY 4.0; this evaluation uses the selcukkubur MLX conversion. The Cohere models use nativ-community's Apache-2.0 4-bit conversions.

```sh
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' "$BOT_PYTHON" -B -m tests.evals.local_asr_comparison prepare "$NEW_AUDIO_DIR"
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' "$ASR_PYTHON" -B -m tests.evals.local_asr_comparison decode nano "$MODEL_DIR" "$NEW_AUDIO_DIR" --partials
```

The separate `tests.evals.local_asr_privacy_stress` module prepares, decodes and grades synthetic controls against the real ordinary-voice classifier. Across four models, all 48 controls passed: a public greeting, an explicitly private turn, five private continuations and five private quotations at relative levels from 0 through −24 dB per model. A missing qualifier that turns a private quotation into an eligible greeting is a failure even if the transcript contains no canary. No provider was contacted during grading.

88 tests passed across the comparison, development probe, fixtures, speaker gate and ordinary voice privacy integration. Release selection remains open pending independent screening and finalist evidence, the safety and latency gates, and the chosen-host qualification in §3.5. No production setup, subscription traffic or device changes.
