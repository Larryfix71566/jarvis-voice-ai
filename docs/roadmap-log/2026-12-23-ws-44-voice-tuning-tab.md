---
date: 2026-12-23
system: claude
rows: [WS-44]
prs: []
---

# Voice tab: tune the local voice by ear

Request (2026-12-22, relayed in the task brief): sliders for the parts of the local voice that matter, and a place to play the current voice and hear each adjustment as it is made. Of the mockups, the "Voice tab in the app drawer" (option B) was chosen. Landed via this PR.

## What changed

- **Speech service** (`services/mortimer-speech/tuning.py`, `mortimer_speech.py`). A per-voice settings file, `models/tuning.json` (git-ignored; `MORTIMER_SPEECH_TUNING_FILE` overrides the path), keyed by the voice id the bot sends. It is written atomically and re-read when its mtime changes, so a save is heard on Mortimer's next sentence with no restart. An unreadable file or entry is logged once and ignored. New routes on 127.0.0.1:7863: `GET /tuning` and `PUT /tuning/{voice}` (refused with 403 when the request carries an `Origin` header). `POST /synthesize` takes an optional `tune` that overrides the saved settings for one request.
- **Kokoro knobs.** Blend of up to three Kokoro voices (style vectors through `get_voice_style`, offered only when the installed kokoro-onnx has it). Speed. Pitch, −400 to +400 cents: tape-style, a windowed-sinc resampler, with the engine speed compensated so the length stays the same. Body (low shelf 220 Hz), mud (360 Hz), presence (2.85 kHz), air (5.3 kHz), each ±12 dB. Gain −12 to +6 dB, with a soft limiter above about −1 dBFS. The DSP is numpy only and carries filter state across streamed chunks. It runs only when pitch, EQ or gain is non-zero.
- **Unchanged.** With no settings file, the output is byte for byte what it was. The bot is untouched and still sends only `{text, voice}`. The designed (Jarvis) voice and its Full Isolation chain are untouched, and its knobs are not tunable yet.
- **App.** A ninth drawer tab, "Voice" (`DrawerState.tabKeys` and `UI_TABS` together). It has a voice picker, a preview line with play and a small scope, identity blend, delivery (speed, pitch) and tone EQ sliders, and a footer with the unsaved-change count, Revert and "Use this voice". Ranges come from `GET /tuning`. A preview replays when a slider is released. Playback is `AVAudioPlayer` on an in-memory WAV, with no `AVAudioEngine` and no input. The session microphone is muted while a preview plays, and turned back on afterwards only if this preview muted it and it is still off. Jarvis is in the picker with its sliders greyed out.

## Shared names for §3

No new port, launchd label, migration or credential. New names, for the batch to record under WS-44: env `MORTIMER_SPEECH_TUNING_FILE` (service only), runtime file `services/mortimer-speech/models/tuning.json` (git-ignored by `.gitignore`'s `models/`), routes `GET /tuning` and `PUT /tuning/{voice}` on 7863, the `tune` field on `POST /synthesize`, and drawer tab key `voice`.

## What was run

- `pytest tests/unit` on the cloud checkout (Python 3.11, `requirements-lock.txt`): 10441 passed, 133 skipped, 1 failed, 1 error. A full run of a clean `origin/next` (8150604) gave the same failure and the same error, with 10378 passed (63 fewer: the new file). The failure is `test_current_request_arrival.py::…[interrupted-deferred-True]`. The error is `test_ws_transport.py::test_build_websocket_transport_wraps_the_fastapi_transport`, which passes when its file runs alone.
- The new `tests/unit/test_mortimer_speech_tuning.py` (63 cases) passes with numpy 1.26 (the bot venv) and with numpy 2.5.5 and kokoro-onnx 0.6.1 (the service's `requirements.txt`).
- **Real Kokoro** (`bm_daniel`, kokoro-onnx 0.6.1, CPU, Linux). The old and new service gave the same SHA-256 for the same sentence with no settings file. A tuned request (blend 70/30 with `bm_george`, speed, pitch, EQ, gain) and a saved entry both returned audio with no clipping (peak −4.8 dBFS). Nobody listened to it.

## Not covered

- Swift was not compiled here (no toolchain). The CI `swift-tests` job is its first build. The new `VoiceTuningModelTests` and the tab-strip tests, now expecting Voice as the last tab, run there first.
- Nothing has run on Larry's Mac: not the installed kokoro-onnx version, not the blend with it, not the sound through his speakers, the mic mute or the wake word. With the wake word on, a muted mic feeds the wake listener, so a preview line that says the wake word could wake it. The default line avoids it.
- `scripts/deploy_main.sh` does not restart `com.mortimer.speech`, so the new routes need one `launchctl kickstart -k gui/$(id -u)/com.mortimer.speech` after deploy. Until then the tab says the service is running older code.

## Next actor

- larry: merge and deploy, restart the speech service once, open the Voice tab, play Daniel and move one slider at a time. Delete `services/mortimer-speech/models/tuning.json` to undo.
