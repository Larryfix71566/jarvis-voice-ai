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
| `POST /synthesize` `{"text", "voice", "speed"?}` | raw 16-bit signed little-endian mono PCM at 24000 Hz, streamed per phrase; `X-Sample-Rate` header; 400 on a bad request, 503 while a designed voice is not ready, 500 on engine failure |
| `POST /warm` `{"voice"}` | starts loading a designed voice and returns at once: `{"ok": true, "voice", "state"}`; 400 for a bad body or unknown voice; a Kokoro voice answers `ready` |

A client that hangs up mid-stream (barge-in) stops the synthesis.

## Designed voice (optional)

A designed voice is Qwen3-TTS 0.6B Base (`mlx-audio==0.6.9`, Apple silicon, Python
3.11 or newer) conditioned on a short reference WAV that was itself generated
locally by Qwen3-TTS VoiceDesign from a written description. Only text and
locally generated audio are involved: audio from any other TTS service is never
fed to a model (saved clips may only be played for listening comparison).
Kokoro stays the default and the fallback; with no designed voice installed the
service behaves exactly as before.

```bash
rm -rf .venv   # only if the venv is older than Python 3.11
MORTIMER_SPEECH_PYTHON=python3.12 bash services/mortimer-speech/setup.sh --designed
```

`--designed` stops with a clear message if the venv's Python is older than 3.11,
then also installs `requirements-designed.txt`.

**Layout.** One directory per voice under `models/designed/` (git-ignored;
override with `MORTIMER_SPEECH_DESIGNED_DIR`), holding `voice.json` and the
reference clip:

```json
{"voice": "designed:jarvis", "model": "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16",
 "ref_audio": "reference.wav", "ref_text": "<exact words spoken in reference.wav>",
 "lang_code": "english", "description": "<text used to design it>",
 "designed_with": "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-bf16",
 "reference_sha256": "<hex>"}
```

`voice` must be `designed:` plus the directory name; `ref_audio` is a plain
filename inside the directory; its SHA-256 must match `reference_sha256`. An
invalid directory is skipped with a logged warning, never a crash. Valid voices
appear in `GET /voices` after the Kokoro ones, and `GET /health` gains a
`designed` map of states (`cold`, `loading`, `ready`, `failed: <reason>`) only
when at least one exists.

**Loading.** Each voice loads in the background at startup (all MLX work runs on
one dedicated thread). Until it is `ready`, `POST /synthesize` for it answers
`503` with `{"ok": false, "error": ..., "state": ...}` and starts the load if it
was cold or failed; the caller should use Kokoro or retry. `POST /warm` does the
same on demand. The designed voice ignores `speed`.

**`design_voice.py`** (run with the service venv's Python):

| Subcommand | Purpose |
|---|---|
| `prompt-fields --details FILE` | print description/prompt/label/name text fields of a JSON export (text only; stdlib) |
| `takes --description-file F --out DIR [--count 4] [--sentence T] [--play]` | render seeded VoiceDesign takes to `DIR/take_N.wav` plus `takes.json` (needs mlx-audio) |
| `pick --take WAV --takes-json J --name NAME --out models/designed [--force]` | install a take as `designed:NAME`, write `voice.json`, and confirm discovery accepts it (stdlib) |
| `bench --voices-dir D --voice designed:NAME [--compare-dir DIR] [--kokoro-model-dir DIR] [--runs 3] [--play] [--save DIR]` | time first-audio latency and real-time factor with the service's own engine class; compares against recorded Kokoro numbers and live Kokoro when available. Changes nothing in the app or `.env` |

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
`test_mortimer_speech_designed.py` and `test_design_voice.py` cover the designed
voice with injected fake loaders; mlx is never needed.
