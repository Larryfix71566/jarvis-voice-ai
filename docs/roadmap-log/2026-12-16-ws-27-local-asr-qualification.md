---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: [541]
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

## Screening and release decision

The separate 60-case ASR screen ran three times on each of four pinned models under network denial. Cohere Nano and 2B reproduced all 60 normalized transcripts and all 57 scored slots on each repetition. Whisper reproduced 57 transcripts and 54 slots; Parakeet reproduced 55 transcripts and 54 slots. Number words and numerals were equivalent in this screen. These 720 recognitions measure ASR accuracy. They do not exercise the downstream tool or establish task success. The 100-case final inventory was rendered, hash-committed and checked for separation from development and screening. It remains unused. Screening commitment: `48727663049581fc7285edf461086323c7d8168880aced66ad61ccb9a2372b95`. Final commitment: `b823b3028e2d78bfb2637415230eb89705ec822d9f0f565d2abb89b713f46df3`.

At −36 dB all four candidates dropped the private lead-in and produced a greeting eligible for external use. Whisper also did so at −30 dB. No provider was contacted. Marking all omitted non-silent samples confidential fixed these cases but blocked a public greeting after room noise. Rechecking discarded audio locally for speech and requiring a synthetic uninterrupted-capture indication passed the expanded controls for Nano, 2B and Parakeet. Whisper still failed at −30 dB. The capture continuity indication in this experiment is supplied by the fixture; the native transport's captured-PCM callback drops its level/timing argument. These results do not establish source provenance in the installed app.

At the alternate 0.8-second endpoint the paused London, Ontario fixture produced finals at 1.696 and 3.296 seconds. Replaying these segments to the bundled Smart Turn v3.2 analyzer returned COMPLETE at both boundaries. It marked the first complete with probability 0.986. The 2.5-second setting kept the location together. A replay of the actual two-word turn-start strategy accepted Cohere Nano's correct interruption preview at 1.023 seconds. Parakeet also accepted the incomplete “Stop sp.” preview. Simulated missing speaker authority suppressed all four interruptions. These are callback and segment measurements. Neither setting demonstrated the required audible stop and completed interrupting turn.

107 regression tests passed. Decision: retain the installed route. No tested configuration has met the combined privacy, pause and useful-playback criteria. Preserve the failing audio and authority cases for the next turn-boundary change. The native input path needs a reliable session/turn capture-continuity signal and a normal-entry-point replay covering authority, routing and playback before the WS-43/44 integration handoff. The prepared final corpus, installed no-egress checks, physical playback and three-day observation remain open. WS-29 stays under its separate gate.
