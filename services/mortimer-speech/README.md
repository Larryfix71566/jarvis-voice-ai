# mortimer-speech

Local text-to-speech for Mortimer (WS-44 item E, closure plan 10.5). Kokoro
(`kokoro-onnx`) runs in this service's own Python environment with numpy 2, so
the bot keeps `numpy==1.26.4` and never imports Kokoro. The bot reaches it
through `jarvis/bot/local_tts.py` when `JARVIS_TTS_PROVIDER=kokoro`.

It listens on `127.0.0.1:7863` only; the host is not configurable.

## Setup (once)

```bash
bash services/mortimer-speech/setup.sh     # venv + deps + model download (~330 MB)
```

`MORTIMER_SPEECH_PYTHON` picks the interpreter (default `python3`). The model
and voices files go to `services/mortimer-speech/models/` (git-ignored);
override with `MORTIMER_SPEECH_MODEL_DIR`, or `MORTIMER_SPEECH_MODEL` and
`MORTIMER_SPEECH_VOICES` for exact paths. `MORTIMER_SPEECH_PORT` changes the
port (keep the bot's `JARVIS_LOCAL_TTS_URL` in step).

## Run

```bash
lsof -i :7863                              # must print nothing
bash services/mortimer-speech/run.sh
curl -s http://127.0.0.1:7863/health
curl -s http://127.0.0.1:7863/voices
```

Under launchd: `python scripts/launchd_gen.py --install --only speech`
(`com.mortimer.speech`; also written automatically when
`JARVIS_TTS_PROVIDER=kokoro`, or with `--speech`).

## API

| Route | Result |
|---|---|
| `GET /health` | `{"ok": true, "engine": "kokoro-onnx", "sample_rate": 24000}` |
| `GET /voices` | `{"voices": [...], "sample_rate": 24000}` |
| `POST /synthesize` `{"text", "voice", "speed"?}` | raw 16-bit signed little-endian mono PCM at 24000 Hz, streamed per phrase; `X-Sample-Rate` header; 400 on a bad request, 500 on engine failure |

A client that hangs up mid-stream (barge-in) stops the synthesis.

## Bot settings

```
JARVIS_TTS_PROVIDER=kokoro        # unset (or elevenlabs) is the rollback
JARVIS_LOCAL_TTS_VOICE=<voice id> # no default; refuses at startup if unset
```

With `kokoro`, `ELEVENLABS_API_KEY` is not required and `set_voice` does
nothing (it says so).

## Tests

`tests/unit/test_mortimer_speech_service.py` uses a fake engine and needs only
`aiohttp`; it skips if that is absent. Kokoro itself is never needed by tests.
