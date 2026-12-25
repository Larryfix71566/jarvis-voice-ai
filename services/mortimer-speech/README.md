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
| `POST /synthesize` `{"text", "voice", "speed"?, "tune"?, "preview"?}` | raw 16-bit signed little-endian mono PCM at 24000 Hz, streamed per phrase; `X-Sample-Rate` header; 400 on a bad request, 503 while a designed voice is not ready or busy, 500 on engine failure |
| `POST /warm` `{"voice"}` | starts loading a designed voice and returns at once: `{"ok": true, "voice", "state"}`; 400 for a bad body or unknown voice; a Kokoro voice answers `ready` |

A client that hangs up mid-stream (barge-in) stops the synthesis.
`POST /synthesize`, `POST /warm` and `PUT /tuning/{voice}` answer 403 to any
request carrying an `Origin` header: a browser sends one even on a "simple"
cross-site POST, and the bot (aiohttp) and the native app (URLSession) send
none. Before this, any web page open on the Mac could make Mortimer speak.

## Voice tuning

The native app's drawer has a **Voice** tab that plays a line, lets you move
sliders, and saves the result. Everything it does goes through three
additions to this service (`tuning.py`); the bot is not involved.

| Route | Result |
|---|---|
| `GET /tuning` | saved settings, `defaults`, slider `ranges`, `notes`, each voice's `knobs`, and the Kokoro voices `blend` can use. A designed voice's row also carries its own `ranges` (each with a `group`: delivery, tone, advanced) and `notes`, and a `note` when something needs saying |
| `GET /compare/{voice}` | a designed voice's comparison clip as raw PCM, for the Voice tab's Compare section; 404 when it has none, 403 with an `Origin` header |
| `PUT /tuning/{voice}` | replaces one voice's settings and saves them; 403 if the request carries an `Origin` header, 400 for an unknown voice or a bad value |
| `POST /synthesize` `"tune": {...}` | optional; overrides the saved settings for that request only |
| `POST /synthesize` `"preview": true` | optional; marks a tab preview. Kokoro ignores it. For a designed voice the take is seeded (seed 1, so every replay is the same take; the worker is reseeded at random afterwards, so live speech stays varied), the clip is sent whole, and live speech wins: a preview is refused while Mortimer speaks with that voice and is stopped by a live sentence or a newer preview, each as `503` with `state: "busy"` |

Settings live in `models/tuning.json` (git-ignored; override the path with
`MORTIMER_SPEECH_TUNING_FILE`), keyed by the voice id the bot sends:

```json
{"version": 1, "voices": {"bm_daniel": {
  "speed": 0.94, "pitch_cents": 0,
  "blend": [{"voice": "bm_daniel", "weight": 0.7}, {"voice": "bm_george", "weight": 0.3}],
  "body_db": 0, "mud_db": 0, "presence_db": 0, "air_db": 0, "gain_db": 0}}}
```

Precedence per field: `tune`, then a top-level `speed`, then the saved entry,
then the default. Every request re-checks the file's mtime, so a save is heard
on Mortimer's next sentence with no restart. Writes are atomic (temp file then
`os.replace`). An unreadable file, or one bad entry, is logged once and
ignored. **No file is today's sound byte for byte**; deleting the file is the
undo.

| Knob | Range | What it does |
|---|---|---|
| `blend` | up to 3 Kokoro voices, weights 0 to 1 (normalised) | mixes the voices' style vectors (`get_voice_style`); offered only when the installed kokoro-onnx has that method |
| `speed` | 0.5 to 2.0 | Kokoro's own pace |
| `pitch_cents` | -400 to +400 | tape-style: windowed-sinc resampling, with the engine's speed compensated so the length stays put (formants move too; the engine speed is clamped to 0.5..2.0) |
| `body_db` | -12 to +12 | low shelf, 220 Hz |
| `mud_db` | -12 to +12 | peak, 360 Hz |
| `presence_db` | -12 to +12 | peak, 2.85 kHz |
| `air_db` | -12 to +12 | peak, 5.3 kHz |
| `gain_db` | -12 to +6 | output level, then a soft limiter above about -1 dBFS |

The EQ, pitch and gain run in numpy on each streamed chunk with state carried
across chunks; they run only when one of them is non-zero.

### Designed voices (Jarvis)

A designed voice may carry a clip to compare it with while tuning. Put a 16-bit
mono 24000 Hz WAV of at most 30 s in its folder and name it in `voice.json`:

```json
"compare": {"audio": "compare.wav", "text": "What the clip says.", "label": "Movie sample"}
```

The Voice tab then plays the clip, this voice saying the same words with the
sliders as they are, or both. The clip is only played; it never reaches a model.
A bad clip is left out with a warning and the voice still works. Keep such clips
out of git like every other voice file.

The Voice tab opens on the voice Mortimer is using and loads a designed voice
itself when it is chosen.

A designed voice is tunable once it is `ready` (before that its row says it is
loading; press Revert in the tab to look again). Values are absolute and their
defaults are today's sound; only values that differ from the default are kept
or applied, so a voice with nothing saved, or with every slider where it
started, takes exactly the code path it took before tuning. The four bands
reuse Kokoro's keys because they are the same four places in the spectrum, but
for Jarvis they are the Full Isolation chain's own peaking filters.

| Knob | Range (default) | Applied by | Voices |
|---|---|---|---|
| `speed` (Pace) | 0.8 to 1.25 (1.0) | pitch helper `--rate-milli` (`tuning.helper_args`) | Full Isolation |
| `pitch_cents` | -400 to +600 (+100) | pitch helper `--cents` | Full Isolation |
| `expressiveness` | 0.5 to 1.1 (model's own) | `generate(temperature=)` (`tuning.generate_args`) | all designed |
| `body_db`, `mud_db`, `presence_db`, `air_db` | -6 to +6 (1.9, -1.5, 1.8, 0.65) | the four peaking filters (`tuning.isolation_params` → `full_isolation.IsolationStream`) | Full Isolation |
| `gain_db` (Volume) | -12 to +6 (0) | output gain and soft limiter (`tuning.designed_pcm`) | all designed |
| `overlap` (advanced) | 3 to 32 (16) | pitch helper `--overlap` | Full Isolation |
| `body_hz`/`_q` … `air_hz`/`_q` (advanced) | see `DESIGNED_KNOBS` (225/0.85, 360/0.85, 2850/0.9, 5300/1.1) | the same four filters | Full Isolation |
| `top_p`, `top_k`, `repetition_penalty` (advanced) | 0.7 to 1, 10 to 100, 1.5 to 2 (model's own) | `generate(top_p=, top_k=, repetition_penalty=)` | all designed |

The sampling knobs (mlx-audio 0.6.9 `Qwen3TTS.generate` takes all four by
these names) appear only once the model is loaded, because their defaults are
read from it (`Qwen3TTS._resolve_generation_options`: the checkpoint's
generation config, else 0.9, 50, 1.0, 1.05). mlx-audio raises the repetition
penalty to at least 1.5 when cloning from a reference, so the slider starts
there. Pitch, pace and smoothing need the rebuilt pitch helper
(`setup.sh --pitch-helper`); with an older build they are hidden and the row
says so, and saved values for them are ignored with one warning. If saved
settings fail before any audio (a helper that rejects them, a value the model
refuses), that sentence is spoken again with the original sound, not handed to
the fallback voice, and the row says so until a later sentence works with
them or they are saved again. A top-level `speed` is still ignored for
designed voices; the bot never sends one.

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

**Loading.** Discovery at startup does not load designed models. The bot calls
`POST /warm` for its selected designed voice on session start and voice change;
all MLX work runs on one dedicated thread. Until it is `ready`, `POST /synthesize` for it answers
`503` with `{"ok": false, "error": ..., "state": ...}` and starts the load if it
was cold or failed; the caller should use Kokoro or retry. `POST /warm` does the
same on demand. The designed voice ignores `speed`.

**Memory and conditioning.** The pinned Qwen engine keeps one exact reference
speaker embedding in memory, keyed by loaded array identity and sample rate.
The reference arrays are read-only in the service; switching references
replaces that cache entry. Generated speech is never cached. Model weights,
sampling, pitch/tone defaults, and saved tuning are unchanged. MLX's reusable
allocator cache is capped at 128 MiB (live tensors are not capped). Generator
cleanup resets streaming decoder state and releases unused allocations even
when a request is cancelled or fails. A warmed model stays resident for fast
subsequent speech; switching back to Daniel does not unload it. A service that
has only used Daniel never loads it.

For a matching local, unquantized `model.safetensors` checkpoint, text
embeddings are now read by row from a read-only file mapping. The full
vocabulary table need not be allocated in Metal memory. Every token still
gets the original row, with BF16 bits reinterpreted exactly; no vocabulary is
removed or weights quantized. Other layouts (including quantized/sharded
tables or a hub identifier) keep the native embedding. Checkpoint bytes must
remain unchanged for the loaded model's lifetime: an in-place file change is
refused on the next lookup, allowing the normal synthesis-failure fallback.
The mapping remains open with the model; clean file-backed pages are
reclaimable by macOS, unlike a permanently allocated full Metal table.

Full Isolation effects run on one additional worker. First PCM is prioritized;
after it is sent, effects overlap the model preparing the next chunk.
There is at most one effects task and one prefetched model
chunk; its PCM queue has one slot instead of two, preserving the previous
source-pull backpressure bound. The effects keep their original order and
settings. Pending effects are joined before flush, reset, retry, or another
turn; cancellation discards pending output and never flushes a tail. All MLX
work and preview seeding remain on the original model worker. Qwen checks
cancellation between acoustic prediction steps as well as at streamed PCM
boundaries, so a disconnect can stop prefetched generation sooner. A running
GPU operation or denoiser call still must finish.

**Offline efficiency benchmark.** Use the speech interpreter with `psutil`
installed, the compiled Full Isolation helper beside that interpreter, and
local model/reference assets. The benchmark has no listener or playback, uses
synthetic text, forces Hugging Face offline mode, and writes only hashes and
metrics to the supplied JSON path. It does not use the running service.

```bash
python scripts/benchmark_jarvis_efficiency.py \
  --service-dir services/mortimer-speech \
  --designed-dir /absolute/local/designed \
  --kokoro-model /absolute/local/kokoro-v1.0.onnx \
  --kokoro-voices /absolute/local/voices-v1.0.bin \
  --voice designed:jarvis --novel-text --runs 21 \
  --output /private/tmp/jarvis-efficiency.json
```

Run baseline and candidate in separate processes, sequentially, with the same
assets/environment. `--repeat-text` isolates repeated-text measurements;
`--vary-seed` checks different reproducible takes, and `--tune` takes a JSON
object of designed-voice settings for paired tuning comparisons.
`--cancel` measures drain after first PCM, and `--alternate-cancel` also checks
complete requests after cancellation. `--cpu-workers 2` adds bounded synthetic
CPU competition, not a substitute for actual hearing/router acceptance.
For Daniel use `--voice bm_daniel`; `--startup-all` simulates the old eager
model loading. Keep the first request separate from warm p50/p95. RTF is wall
time / audio duration (lower is better), omitted for cancelled requests.
The engine-level preview seed fixes sampling for hash comparisons; HTTP
preview buffering and physical playback latency are not included.
On macOS, prefer the sampled process-tree **physical footprint** to RSS alone:
it includes compressed memory and Metal allocations. Both are reported, along
with CPU time and MLX active/cache/peak allocations. Ten-millisecond sampling
can miss shorter spikes; tree totals may count shared pages more than once.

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
`test_mortimer_speech_tuning.py` covers the settings file, the tuning routes and
the post chain the same way (aiohttp and numpy).
`test_mortimer_speech_tuning_jarvis.py` covers designed-voice tuning with a fake
model, a fake denoiser and a fake pitch helper that speaks the real pipe
protocol (aiohttp, numpy and scipy); it checks that nothing saved reproduces
the original chain byte for byte.
`test_mortimer_speech_designed.py` and `test_design_voice.py` cover the designed
voice with injected fake loaders; mlx is never needed.

### Full Isolation (opt-in designed voice)

Full Isolation v1 keeps the selected British reference's tone, applies the
24 kHz richness EQ, local DPDFNet noise isolation, continuous Core Audio
pitch (+100 cents, unchanged pace), and clarity EQ. No echo is added.
Those are the defaults; the Voice tab can change each of them (see Voice
tuning). After pulling a change to `full_isolation_pitch.swift`, rebuild only
the helper with `bash setup.sh --pitch-helper` (it keeps the old helper if the
new one does not answer `--capabilities`), then restart the service.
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
