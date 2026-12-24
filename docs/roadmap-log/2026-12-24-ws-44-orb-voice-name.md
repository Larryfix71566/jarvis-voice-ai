---
date: 2026-12-24
system: claude
rows: [WS-44, WS-41]
prs: [586]
---

# WS-44: the voice in use, named under the orb

System: Claude. Session: https://claude.ai/code/session_01EHREEX7dEfVrfnPJtoEBza. Branch: `claude/orb-voice-name-20261224` into `next`.

Request (Larry, 2026-12-24): "I also want to see what voice we are using under the orb and I want to default to our version of Jarvis as the default. I also didn't see the voice edit page we created in the last test".

## What changed

- **Under the orb:** a "Voice: Daniel" line below the model name while connected. It names the voice being heard. When the fallback stands in for the chosen voice it says so: "Voice: Daniel (Jarvis not ready)".
- **How:** `voice/routes` gains `voice_name` (`jarvis/bot/route_status.py`). `LocalSpeechTTSService` records when its fallback speaks and calls `on_voice_heard`; `pipeline.py` answers by sending `voice/routes` again, as it does after a model change. A failure there is logged and never stops a sentence.
- **Also corrected:** after a voice change mid-session the ring's words kept the engine and voice the session started with. They now follow the voice.
- An older app ignores the new field; an older bot shows no voice line.

## The voice page

The page is in production. On 12-24 at 12:25 Mortimer opened it (`ui_control drawer_open tab=voice`) and Larry reported an error on it. The speech service was then still running the code from before the tuning routes; it was restarted at 13:04 and `GET /tuning` answers with 54 voices. The page has not been looked at in the app since.

## Tests ran the real daily model check

`test_status_daily.py::test_main_always_exits_zero` and the scheduler tests in `test_harness_brief.py` call `jarvis.status.daily.main()`, which ends with the real WS-41 check. Every suite run read public pages, asked the Claude CLI on whatever login it found and wrote `data/status/`. After #585 the `available_models.json` it leaves also changes the registry, which failed `test_model_registry_split.py` and `test_voice_model.py` on the next run. `tests/conftest.py` now refuses the real check and points the tested-models file at a temporary path.

One unisolated run by this session on 12-24 (14:43) reached production: notices 89 and 90 (`model-sync`, near-repeats of the genuine 88) are in the real database, undelivered. It also used a few Claude subscription probes. No branch was pushed and no PR opened. How that run came to use the production database path was not established. Run the suite with a separate `HOME` and `JARVIS_DB_PATH`.

## Not done

- **Jarvis is not the default yet.** The setting exists (`JARVIS_TTS_PROVIDER=designed`), but the voice is not installed. It needs the origin of its reference recording (row WS-44, "Let's emulate": no other TTS service's audio as model input) and a staging redone for #583 and #584.
- Not tried in the installed app, nor with the real Jarvis voice loading.

## What was run

- `tests/unit` and `tests/ci`, isolated environment: 10,703 passed, 132 skipped (they need release-only setup). `data/status/` stayed empty.
- `tests/integration`, isolated, before the test-isolation change: 277 passed, 4 skipped.
- JarvisKit, the two affected suites: 65 passed.
- MortimerHost: 862 run; all pass except `WindowVisibilityTests` (24 assertion failures). The Mac was locked, and that suite needs visible windows. Not yet rerun unlocked.
- A capture of the ring, model, voice line and key looked right; the line fits.
