---
date: 2026-11-29
system: claude
rows: [WS-44]
prs: []
---
# WS-44 item E: local speech runs as its own process, behind JARVIS_TTS_PROVIDER

System: Claude Sonnet 5.5, dispatched by the WS-44 Claude thread (closure plan section 10.2 row E, section 10.5).

- **Change:**
  - `services/mortimer-speech/`: a localhost-only (127.0.0.1:7863) Kokoro service with its own requirements (numpy 2), `setup.sh`, `run.sh`, README. `GET /health`, `GET /voices`, `POST /synthesize` returning streamed raw 16-bit mono PCM at 24000 Hz.
  - `jarvis/bot/local_tts.py`: a small pipecat `TTSService` that calls it; closing the stream on interruption stops the service.
  - `jarvis/bot/providers.py`: the only place `JARVIS_TTS_PROVIDER` is interpreted (`elevenlabs` default, `kokoro`). `pipeline.py`'s TTS block calls `build_tts`. `JARVIS_LOCAL_TTS_VOICE` has no default: kokoro without it refuses at startup. `set_voice` and the `voice/set` message do nothing under kokoro (and say so). The ElevenLabs key is required only for elevenlabs (`jarvis/config.py`, `scripts/check_env.py`).
  - `scripts/launchd_gen.py`: optional `com.mortimer.speech` daemon, written only when the provider is kokoro or `--speech` is passed.
  - ROADMAP.md: the WS-44 block copied verbatim from `main` (needed so `check_roadmap.py` accepts this log on `next`).
- **Not done:** no Mac run; the Kokoro model was never loaded in this session; no Swift change; the voice id is not chosen.
- **Rollback:** unset `JARVIS_TTS_PROVIDER`.
