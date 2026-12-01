---
date: 2026-12-01
system: claude
rows: [WS-44]
prs: []
---
# WS-44: a locally designed jarvis-like voice, behind JARVIS_TTS_PROVIDER=designed (off)

System: Claude Opus 5.5 (WS-44 Claude thread: design, review, Mac script), Claude Sonnet 5.5 (two dispatched helpers: service side and bot side).

Larry asked on 2026-12-01 to get the jarvis voice active on local speech ("We should already be on local voice with Daniel now we need to get Jarvis active"). The terms check (Claude Duet project file `jarvis-clone-terms-2026-12-01.md`) found that ElevenLabs' Prohibited Use Policy §12 most plausibly bars using its output to build a replacement voice. Asked whether to clone anyway or emulate, Larry answered "Let's emulate" (18:24 UTC). So no ElevenLabs audio is model input anywhere in this change: the saved jarvis clips are only played next to the new voice for listening.

- **Change:**
  - `services/mortimer-speech/`: optional designed voices. Each is a folder under `MORTIMER_SPEECH_DESIGNED_DIR` (default `models/designed/`, ignored by git) holding `voice.json` and a `reference.wav`. The reference clip is made on the Mac by Qwen3-TTS 1.7B VoiceDesign from a written description; the voice then speaks through Qwen3-TTS 0.6B Base (mlx-audio 0.6.9) conditioned on that clip. Voice ids start `designed:`. All MLX work runs on one thread; a voice that is still loading answers `/synthesize` with 503 and its state; new `POST /warm`; `/health` lists designed-voice states only when there are any. With no designed voice installed the service is unchanged. `requirements-designed.txt` and `setup.sh --designed` (Python 3.11 or newer) install mlx-audio. `design_voice.py` makes takes, saves the picked take as a voice, prints description fields from a saved voice-details file, and times the voice against Kokoro.
  - `jarvis/bot/providers.py`: `JARVIS_TTS_PROVIDER=designed` speaks `designed:jarvis` through the same `LocalSpeechTTSService`. `JARVIS_LOCAL_TTS_VOICE` stays required as the Kokoro fallback. Usage labels `local` / `qwen3-tts-0.6b-base`; `set_voice` stays a no-op as under kokoro.
  - `jarvis/bot/local_tts.py`: in designed mode, a non-200 before any audio (still loading, unknown voice, failure) retries the sentence once with the fallback Kokoro voice; the next sentence tries the designed voice again. On start it asks the service to warm the voice (2 s timeout, errors ignored). Kokoro mode is unchanged.
  - `jarvis/bot/route_status.py`: the orb ring names the designed voice instead of "Kokoro". `scripts/launchd_gen.py`: the speech job is wanted under designed too. `.env.example`: comment only.
  - ROADMAP.md §3: the `designed` value and `MORTIMER_SPEECH_DESIGNED_DIR` reserved in the WS-44 entry before use.
  - Mac script (Claude Duet project file `mortimer/designed-voice-2026-12-01/designed_voice_mac_test.sh`): throwaway venv in `~/mortimer-designed-voice`, edit the description, four takes, pick one by ear, time it against Kokoro (recorded 30 Nov: opener first audio 0.281 s, RTF 0.193), play each render next to the saved jarvis clip. It touches nothing in the running app.
- **Verified in the cloud container:** the new and changed unit tests (service, design tool, providers, local client, route status, launchd, voice switch, config) and the TTS cases in `tests/integration/test_bot_wiring.py`, all with fake engines and a fake HTTP server; `ruff check --select F` on changed files.
- **Not done / untested:** nothing ran on a Mac; mlx-audio was never imported, no model was downloaded or loaded (Hugging Face is unreachable from the container, so the download sizes are unknown); first-audio time, RTF, memory and GPU contention with the local LLM are unmeasured; the fallback was tested against a fake service only; the §10.4 row 9 bake-off (Pocket TTS) and the blind A/B (`scripts/tts_ab.py`) were not run; no Swift change; `config/voices.yaml` untouched. The provider is not turned on anywhere.
- **Branch:** `claude/project-thread-t7mj6b` (this session's assigned branch), not a `claude/ws44-…` branch.
- **Rollback:** unset `JARVIS_TTS_PROVIDER` or set it back to `kokoro`; removing `models/designed/` turns the service back into Kokoro-only.
- **Next:** Larry runs the Mac script and picks a take. Turning it on (copy the voice into the speech service, `setup.sh --designed`, `JARVIS_TTS_PROVIDER=designed`) waits for his yes.
