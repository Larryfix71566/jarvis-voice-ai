---
date: 2026-12-23
system: claude
rows: [WS-44]
prs: []
---

# Voice tab: tune Jarvis

Request (2026-12-23, relayed in the task brief): "We are looking to tune Jarvis specifically." The Voice tab from #570 had Jarvis in its picker with the sliders greyed out. Jarvis now has its own sliders in that tab. Landed via this PR.

The Jarvis controls come from PR #571 (another Claude session, branch `claude/ws44-voice-tuning-20261222`, a browser page at `/tune`). Its Full Isolation and pitch helper work was ported here into #570's routes and the native tab. Its page, its `/tune` routes and its settings format were not. The scope record for touching the Full Isolation files is CX-45 (claim PR #569, open and not yet merged into `main` on 2026-12-23). CX-45 names #571's branch. This branch is `claude/project-thread-cpjajl`, and its `macos/` edits stay inside #570's Voice tab files.

## What changed

- **Jarvis knobs** (`services/mortimer-speech/tuning.py`, `DESIGNED_KNOBS`). Each value is absolute, and its default is Jarvis's sound today. A value equal to its default is never kept or applied.
  - Pace (`speed`, 0.8 to 1.25) and Pitch (`pitch_cents`, −400 to +600, default +100) go to the pitch helper as `--rate-milli` and `--cents` (`tuning.helper_args`).
  - Expressiveness (`expressiveness`) goes to `generate(temperature=)`.
  - Body, Mud, Presence and Air (`body_db` … `air_db`, defaults 1.9, −1.5, 1.8 and 0.65 dB) are the four Full Isolation peaking filters (`tuning.isolation_params` → `full_isolation.IsolationStream`).
  - Volume (`gain_db`) is an output gain with the Kokoro chain's soft limiter (`tuning.designed_pcm`).
  - Advanced: pitch smoothing (`overlap` → `--overlap`); each band's centre and focus; `top_p`, `top_k` and `repetition_penalty` → `generate()`.
  - A designed voice with no output effect gets only Volume and the four sampling knobs.
- **Sampling knobs.** All four `generate()` argument names were checked in `mlx-audio==0.6.9` (`qwen3_tts.py`, `Qwen3TTS.generate`). Their defaults are read from the loaded model (`_resolve_generation_options`), so these knobs appear only once Jarvis is ready. In that version the repetition penalty is raised to 1.5 when cloning, so its slider starts at 1.5.
- **Full Isolation** (`full_isolation.py`). `IsolationStream` takes optional params. With none it builds the original filters and starts the helper with no arguments. `PreparedIsolation` asks the helper `--capabilities` once at load. An older helper loses pitch, pace and smoothing (one warning, and the tab says so), and the rest still applies. `PitchPipe`'s reply limit follows the pace. `full_isolation_pitch.swift` and `setup.sh --pitch-helper` are #571's versions, unchanged.
- **Routes.** These stay on #570's surface:
  - `GET /tuning`: a ready designed voice's row carries its own `ranges` (each with a `group`) and `notes`, plus a `note` for an old helper or for saved settings that failed. A voice still loading is listed as not tunable yet.
  - `PUT /tuning/{voice}`: saves designed voices too.
  - `tune`: validated per voice. The keys it names replace the saved ones.
  - New field `preview` (boolean) on `POST /synthesize`. For a designed voice it means:
    - a fixed seed (`PREVIEW_SEED = 1`), with a random reseed afterwards, so live speech is never seeded;
    - the clip is sent whole;
    - live speech wins: a preview is refused while that voice is speaking. It is stopped by a live sentence (which waits up to 2 s) or by a newer preview. Each case answers 503 `busy`, which the tab shows as "Mortimer is speaking, try again".
  - Kokoro ignores `preview`.
- **Fallback.** If Jarvis's saved settings fail before any audio, that sentence is spoken again with Jarvis's original sound, not handed to Daniel, and the row says so.
- **Who may call.** `POST /synthesize` and `POST /warm` now refuse any request with an `Origin` header, as `PUT /tuning` already did. `jarvis/bot/local_tts.py` (aiohttp) and the app (URLSession) send none.
- **App.** In `VoiceTuningClient.swift`, `VoiceTuningModel.swift` and `VoiceTab.swift`, the model prefers a row's own ranges, defaults and notes. Knobs beyond the shared seven go in Delivery (Expressiveness) or a folded Advanced section. A tunable voice's note shows under the picker, and previews send `preview: true`. Kokoro rows carry no `ranges`, so Daniel's tab is unchanged.

## Shared names for §3

No new port, launchd label, environment variable or migration. New, for the batch to record under WS-44: the `preview` field on `POST /synthesize`; `ranges`, `notes` and `note` on designed rows of `GET /tuning`, and `group` in those ranges; designed-voice entries in `models/tuning.json`; the pitch helper's `--cents`, `--rate-milli`, `--overlap` and `--capabilities` arguments (answer `tune-1`); and `setup.sh --pitch-helper`.

## What was run

- `tests/unit/test_mortimer_speech_tuning_jarvis.py` is new: 65 cases, ported and adapted from #571's tests. It passes with numpy 1.26 and scipy 1.17 (bot venv, `requirements-lock.txt`). It also passes with numpy 2.5.5, scipy 1.18.1 and kokoro-onnx (the service's `requirements.txt` plus scipy), run with `--noconftest`. What it checks:
  - with nothing saved, the Full Isolation output equals a copy of the original chain byte for byte, over HTTP and directly, and the helper is started with no arguments;
  - every knob changes the output;
  - sampling knobs reach `generate()`;
  - framing holds at every pace;
  - seeding;
  - live speech beats a preview;
  - the original-sound fallback.

  Deliberately breaking the reseed, or one filter's centre, made 2 and 3 of the cases fail.
- `pytest tests/unit/test_mortimer_speech_*.py`: 193 passed.
- `pytest tests/unit -q` (Python 3.11, `requirements-lock.txt`): 10506 passed, 133 skipped, 1 failed, 1 error. A full run of a clean `origin/next` (c7436a35) in the same venv gave 10441 passed (65 fewer: the new file) and the same failure and error: `test_current_request_arrival.py::…[interrupted-deferred-True]` and `test_ws_transport.py::test_build_websocket_transport_wraps_the_fastapi_transport`, as #570's log also recorded.
- `ruff check --isolated --select F` on `services/mortimer-speech/` and the speech tests: clean.

## Not covered

- Swift was not compiled here, neither the Voice tab changes nor the pitch helper; there is no toolchain. CI's `swift-tests` job is the tab's first build. The helper is first built by `setup.sh --pitch-helper` on the Mac.
- No MLX, no real denoiser, no real helper and no Mac. Nobody has heard Jarvis with any changed setting. The ranges are #571's, unproven by ear.
- `mx.random.seed` making two previews the same take is untested: the fake model proves only that the seed is set on the worker thread.
- A noise-isolation on/off control and the reference take are not sliders. The take is offline, and a denoiser bypass could not be measured here.
- Not ported from #571: the `/tune` page and routes, the take cache that replays a take through new effects without regenerating it, Kokoro pace and volume knobs (#570 has its own), and the general Host/cross-site middleware (only the Origin check was added).

## Next actor

- larry: merge and deploy. On the Mac, run `setup.sh --pitch-helper` in the speech service's checkout, then restart `com.mortimer.speech`. Open the Voice tab, pick Jarvis and move one slider at a time. Steps: `mortimer/voice-tuning-2026-12-23/MAC_STEPS.md`.
