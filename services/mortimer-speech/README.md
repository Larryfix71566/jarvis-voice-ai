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

A request is refused with 403 unless its `Host` is this machine (`127.0.0.1`,
`localhost` or `[::1]`), and if its `Origin` or `Sec-Fetch-Site` shows it came
from another site. Without this, any page open in a browser could make Mortimer
speak. The bot and `curl` send neither of the last two and are unaffected. One
exception: clicking a link to `/tune` from another site opens the page in its own
tab. Putting it in a frame stays refused.

## Tuning the voice

Settings can be changed while the service runs. **Nothing saved means exactly
the original sound.** `tuning.py` holds the one table of settings, with ranges,
defaults and a plain sentence for each.

| Voice | Settings |
|---|---|
| Kokoro | pace, volume |
| designed voice | expressiveness, volume; advanced: `top_p`, `top_k`, `repetition_penalty` |
| designed voice with Full Isolation | the above plus pitch, pace, warmth, body, clarity, crispness; advanced: pitch smoothing, and the centre and width of each tone band |

| Route | Result |
|---|---|
| `GET /tune/state` | every voice with its settings table, what is saved, whether it is loaded, and any warning |
| `POST /tune/preview` `{"voice", "text", "settings"?, "seed"?}` | speaks with those settings and saves nothing. PCM like `/synthesize`, plus `X-Tune-Cached: 1` when only the effects were run again. Text up to 600 characters; seed 0 to 4294967295, default 1 |
| `PUT /tune/settings` `{"voice", "settings"}` | saves; the next sentence uses them. `settings` replaces everything saved for that voice |
| `DELETE /tune/settings` `{"voice"}` | back to the original sound |

Send `Content-Type: application/json` on all but the first (415 otherwise). 400
means a bad value and says which; 409 means the pitch helper is too old (below);
503 carries a `state`: `speaking`, `loading`, `failed`, `replaced` or `busy`. A
preview loads a voice that was never loaded, but not one that failed to load:
`POST /warm` (the page's play button) tries that again. In `/tune/state`, a
setting with `"needs_helper": true` depends on the pitch helper below.

- **File.** `models/tuning.json` (git-ignored, so deploys leave it alone),
  written whole or not at all. If it is unreadable, or one voice's entry is not
  valid, that voice uses the original sound, `/tune/state` says so, and the file
  is left as it is until the next save or reset. That save first keeps the file
  it could not use as `tuning.json.bad`; an earlier `.bad` is never overwritten.
- **Settings that do not work.** If a live sentence with saved settings fails
  before any sound, it is spoken once more with the original sound, and
  `/tune/state` and the page say so until the settings work again, are saved
  again or are reset. A failure after sound has started still cuts the sentence
  short, as it always did, and is not reported on the page.
- **Same sentence, same take.** The designed voice says a sentence differently
  every time. Previews fix the seed so that a slider is the only thing that
  changed. Live speech is never seeded. The last 8 takes are kept in memory, so
  tone, pitch and volume changes, and pace on the Full Isolation voice, do not
  wait for the model. Pace on a Kokoro voice does.
- **Mortimer comes first.** A live sentence stops a running preview and waits up
  to 2 seconds for the model; previews are refused while a sentence is being
  made. The service cannot see playback, so a preview may still overlap the end
  of a sentence the app is playing.
- **Pace and `speed`.** A saved Kokoro pace applies when the caller sends no
  `speed`; an explicit `speed` wins.
- **Loudness.** Changing the volume or any tone setting switches on a soft
  limiter, which rounds off peaks above 0.8 of full scale.
- **Pitch helper.** Pitch, pace and pitch smoothing on the Full Isolation voice
  need a rebuilt helper: `bash setup.sh --pitch-helper`, then restart the
  service. That installs and downloads nothing else. With the old helper those
  three keep their original values and everything else still works.

**Not tested:** the Swift helper has not been compiled or run since it gained
arguments, and no tuned sound has been produced with the real MLX model, the
real denoiser or on the Mac. Tests use stand-ins for all three.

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
`test_mortimer_speech_tuning.py` covers tuning with a stand-in pitch helper that
speaks the real pipe protocol.

### Full Isolation (opt-in designed voice)

Full Isolation v1 keeps the selected British reference's tone, applies the
24 kHz richness EQ, local DPDFNet noise isolation, continuous Core Audio
pitch (+100 cents, unchanged pace), and clarity EQ. No echo is added.
Kokoro and other designed voices are unchanged when not using this effect.

On an Apple silicon Mac with Python 3.12 and Xcode command-line tools, use
`bash setup.sh --full-isolation` **in a separate checkout for evaluation**.
This installs the optional packages and compiles a private pipe-only pitch
helper into that checkout's venv. It does not download the denoiser or
change the active voice. Place the owner-approved reference and its existing
`voice.json` in your private designed-voice directory, and add
`"output_effect": "full-isolation-v1"`. Set the manifest's existing `model`
field to an absolute path to the already downloaded local Qwen3-TTS Base
snapshot. The opt-in route will not fetch a missing Qwen model.

Place the pinned Ceva-IP DPDFNet HR model, `dpdfnet8_48khz_hr.onnx`, alongside
that manifest. The service verifies SHA-256
`7b3afbb260a08fe9af3d16e3bda992971be1e7e951d1dee7c2d235f5c43f5631` on load.
Never commit the reference, its transcript, the model weights, or generated
audio. Neither the pitch helper nor the ONNX denoiser makes a network request.

The existing `/warm` and `/health` endpoints report readiness. A failure
before the first PCM chunk returns 503 so the existing designed-mode client
can retry once with its configured Kokoro fallback. After audio begins, a
failure cuts the stream instead of speaking the same reply in two voices.
Client disconnect stops further generation at the next yield and aborts
the pitch process without flushing its buffered audio.
