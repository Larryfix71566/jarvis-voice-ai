---
date: 2026-12-07
system: claude
rows: [WS-44]
prs: [490]
---
# WS-44: ElevenLabs is removed; speech is local only, and set_voice switches local voices

System: Claude (sub-agent of Larry's Claude session, 2026-12-07). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Authority: closure plan §10.4 rows 10 and 11. Larry released row 11's gate on 2026-12-08 02:16 UTC ("you can take all of it"). Standing requirement, ROADMAP §5.1 (2026-12-06): speech is local, with no cloud fallback. Four commits (three, then one of review fixes) on `claude/ws44-remove-elevenlabs-20261207`, based on `next` `b31dd4ea`. Not pushed by this session.

- **Change, providers and config** (`jarvis/bot/providers.py`, `jarvis/config.py`): `JARVIS_TTS_PROVIDER` accepts `kokoro` and `designed`; unset or empty means `kokoro`. `JARVIS_LOCAL_TTS_VOICE` defaults to `bm_daniel`. The ElevenLabs key field, the cloud branch of `build_tts` and the "voice cannot be changed" helpers are gone. `providers.py` is still the only reader of the switch.
- **Change, voice catalog** (`config/voices.yaml`): hand-maintained, `default: jarvis`, two entries: `jarvis` → `designed:jarvis`, `daniel` → `bm_daniel`. The 24 ElevenLabs rows are gone.
- **Change, set_voice** (`jarvis/bot/voice_switch.py`, `jarvis/bot/local_tts.py`, `jarvis/bot/pipeline.py`): one `VoiceSwitcher` per session; the Supervisor tool and the app's `voice/set` message both call its `switch`. A switch pushes `TTSUpdateSettingsFrame(delta=TTSSettings(voice=...))`; `LocalSpeechTTSService._update_settings` applies it, and `run_tts` reads the voice once per sentence. In `pipeline.py`: the ElevenLabs import and construction are removed, `Runtime` gains `voice_switcher`, and the `voice/catalog` message's `current` is the catalog id whose `local_voice` is the active voice, else the raw local voice id.
- **Change, labels** (`jarvis/bot/route_status.py`, `jarvis/bot/usage_watcher.py`): the ElevenLabs class is out of the cloud-service table; the usage observer's defaults are `local` / `kokoro-82m`.
- **Change, scripts**: `scripts/sync_voices.py` and `scripts/probe_tts.py` deleted (both only called the ElevenLabs API; neither had a test file). `scripts/list_voices.py` rewritten: prints the catalog and, when `GET /voices` answers in 2 s, which entries the speech service offers. `scripts/check_env.py`: no TTS key required; new `check_local_speech`. `scripts/launchd_gen.py`: comment only.
- **Change, status, vault, prices** (`jarvis/status/providers.py`, `jarvis/vault.py`, `config/model_prices.yaml`): the service credential entry, the `MIGRATE_NAMES` entry and the price row are removed.
- **Change, structural test** (`tests/unit/test_no_cloud_speech_path.py`, 7 cases): fails if a `.py` under `jarvis/` or `scripts/` imports `pipecat.services.elevenlabs` or the vendor SDK, or names the vendor. Checked by hand: adding a file with that import made 2 of the 7 fail.
- **Change, docs for current behaviour**: `.env.example`, `CLAUDE.md` (the pipeline line, two Commands lines, the voices line, "speech-to-text" in the cloud-dependency sentence), `README.md`.
- **Change, Swift** (`macos/JarvisKit`): `Voice` drops `elevenlabsVoiceID` and gains optional `localVoice` (`local_voice`, `decodeIfPresent`); the `voice_catalog.json` fixture is the two-entry catalog; `AppMessageTests` checks it and adds an older-bot payload; one comment in `JarvisConfig.swift`. Grep over `macos/`, `ios/` and `shared/` finds no other use of the removed field. Not compiled; CI's swift-tests job is the first compile.
- **Change forced by the rebase onto #483** (Codex's local acknowledgement, WS-42): `jarvis/bot/delegation_ack.py` imports `is_local_tts`, so that helper stays in `providers.py`. Two cases in `tests/unit/test_delegation_ack.py` are adjusted: the `elevenlabs` value now raises `TTSConfigError` instead of returning "not enabled", and the wiring case restores the real speech client over the shared fake. `delegation_ack.py` itself is not edited. One import conflict in `pipeline.py` (both sides added imports on adjacent lines); both kept.

**Decisions made for Larry to check**

- **Default provider (D1).** Unset or empty `JARVIS_TTS_PROVIDER` is `kokoro`. `elevenlabs` stops the bot at startup with: "JARVIS_TTS_PROVIDER='elevenlabs': ElevenLabs was removed; speech is local only. Set JARVIS_TTS_PROVIDER to kokoro or designed, or unset it for kokoro."
- **Default voice (D2).** `bm_daniel`, the preset in `KOKORO_RECORDED` (`services/mortimer-speech/design_voice.py`). A `JARVIS_LOCAL_TTS_VOICE=` line that is present but empty still stops the bot, as before; the message now says to remove the line for the default.
- **Catalog (D3).** Two entries. `default:` no longer chooses the starting voice; only the text REPL's `/voice` prints it.
- **Switch rules (D4).** The speech service's `GET /voices` is a flat list of ids and carries no states; designed-voice states are in `GET /health` (`designed` map), so the switch reads `/voices`, and `/health` too for a designed voice, 2 s each. Refusals, fixed sentences: service not answering, "I can't change the voice right now because the local speech service isn't answering."; voice not offered, "I can't switch to that voice because the local speech service doesn't offer it."; designed voice whose state starts with `failed`, "I can't switch to that voice because the local speech service reports that it failed to load." My choices inside the rule: `cold` and `loading` are accepted (the client asks the service to warm the voice and speaks the fallback until it is ready); a designed voice is refused with the first sentence when `/health` does not answer; on the app's `voice/set` path the second and third sentences are spoken with a `TTSSpeakFrame`, the first and an unknown id are silent, and `voice/current` is sent every time. The fallback voice is `JARVIS_LOCAL_TTS_VOICE` under both providers now (before, the kokoro client had none), so a switch to the designed voice under `kokoro` has a fallback.
- **check_env grade (D6).** A speech service that does not answer `/health` is WARN, not FAIL. The script has no other local-service check to copy; WARN is what it uses for Tavily and GitHub. A refused provider value or an empty voice is FAIL.
- **Prices (D8): the row is deleted.** Evidence: a row's cost is computed once at insert (`jarvis/usage_ledger.py:400-405`) and both reports read `COALESCE(reported_cost, computed_cost)` (`jarvis/costs_api.py:46`, `scripts/cost_report.py:80`); neither calls `load_price_map` or `compute_cost`. New test `test_past_tts_usage_keeps_its_cost_after_its_price_row_is_removed` records a row with the old price, removes the row from the map, and gets the same totals.
- **Dependencies (D9): left in place.** `requirements.txt` still has pipecat's `elevenlabs` extra and `requirements-lock.txt` still pins `elevenlabs==2.61.0`; nothing imports them. Removing them is a follow-up for Larry.
- **Structural test exceptions (D12).** D1 needs the vendor's name in the refusal, so `providers.py` keeps exactly one line, `TTS_REMOVED_PROVIDERS = {"elevenlabs": "ElevenLabs"}`, and the test pins that line. `scripts/spoken_acceptance.py` has two comment lines about a 2026-08 observation and no import, URL or key; left unedited, and the test requires its mentions to be comments.
- **A consequence, not a choice:** `scripts/launchd_gen.py` adds the `speech` job to the default set whenever the provider value is valid, which is now always. Its code is unchanged.

**Evidence** (cloud sandbox, Python 3.12, pipecat 1.4.0, no speech service running; `PYTHONDONTWRITEBYTECODE=1 NLTK_DATA=$PWD/tests/fixtures/nltk_data`)

- Baseline, `pytest tests/unit -q -p no:cacheprovider -rf` on `next` `76646189` before any edit: 9328 passed, 141 skipped, 1 error, 0 failed. The error is at teardown of the last test, from the session fixture `owned_pilot_source` ("mutable outputs entered the frozen source fixture"); this sandbox runs as root.
- After, same command on this branch at `b31dd4ea` plus the three commits: 9564 passed, 141 skipped, 1 error, 0 failed. Failing or erroring ids, baseline: `ERROR at teardown of test_build_websocket_transport_wraps_the_fastapi_transport`. After: the same one id. After minus baseline: empty. The two runs are on different bases: the baseline is `76646189`, and the after run is `b31dd4ea` (which adds upstream work merged in between) plus this branch. No baseline was taken on `b31dd4ea`, so "empty" compares this branch on the newer base against the older base.
- Every touched test file (22 files, unit and integration): 655 passed, 8 skipped, and the same fixture teardown error.
- `pytest tests/integration -k "tts or voice or wiring"`: 86 passed, 137 deselected.
- `pytest tests/ci`: 13 passed.
- `python -c "import jarvis, jarvis.config, jarvis.cli, jarvis.runlog"`: imports.
- `ruff check --isolated --select F jarvis scripts tests`: clean on `76646189`; 4 findings on this branch, all in `tests/unit/test_delegation_ack.py` lines 20 and 46 (fixture imports; lines 19 and 42 before this branch added an import and a comment), and the same 4 on `next` `b31dd4ea`'s copy of that file.
- `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings with this file in place.
- `python scripts/check_allowlist.py origin/main...HEAD`: "not a self-edit branch - allowlist not enforced".
- `python scripts/check_skills.py`: SKILLS FAIL with 5 lines, each a `requires_env` variable not set in this sandbox (`JARVIS_SERVICE_TOKEN`, `TAVILY_API_KEY`).
- `scripts/list_voices.py` run here: printed both entries and "did not answer GET http://127.0.0.1:7863/voices within 2 s". `check_local_speech({})` run here: PASS for the provider line, WARN naming `services/mortimer-speech/run.sh`.
- `git grep -il "elevenlabs\|eleven_"`: 91 tracked files on `76646189`; 69 on this branch, of which 46 are historical records (`docs/plans`, `docs/reviews`, `docs/roadmap-log` including this file, `docs/acceptance`, `docs/archive`, `tests/acceptance`, `DEVIATIONS.md`).

**Independent review (2026-12-08): approve with nits, no High finding**

- The reviewer's own full `tests/unit` run on `efbe1e0b`: 1 failed, 9563 passed, 141 skipped, 1 error. The failure was `tests/unit/test_admin_plan.py::test_second_start_while_running_is_refused`, a 0.1 s sleep race under load; it passed 3 of 3 alone and this branch does not touch it.
- **M1, fixed in the fourth commit.** The app's `voice/set` handler awaited the switch inline. On the WebSocket path `ClientMessageProcessor` sits directly after `transport.input()` and awaits each handler, so microphone audio queued behind it; the reviewer measured audio delayed by the handler's full duration, and the service lookup taking up to 3.91 s when the service hangs. Now the switch runs as its own task (the same helper typed turns use; cancelled at session teardown), switches are serialized in arrival order under a lock so the later of two wins, and `GET /health` is asked only for a `designed:` voice, so a Kokoro switch is one request. New test `test_voice_set_does_not_hold_up_the_microphone` uses the real `ClientMessageProcessor` and a 1.5 s switch; on `efbe1e0b` it failed with "the microphone frame waited 1.50s behind voice/set".
- **N1, test added.** "One sentence, one voice" was not pinned: making `run_tts` read `self._voice` at each use left the tests green. New test `test_a_voice_change_mid_sentence_does_not_reach_that_sentence`; under that mutation it fails (1 failed, 21 passed).
- **Checks after the review fixes** (same sandbox and flags): full `tests/unit` 9567 passed, 141 skipped, 1 error (the same fixture teardown id), 0 failed; `tests/integration/test_bot_wiring.py` with `test_voice_switch.py` and `test_local_tts_client.py` 137 passed; `tests/ci` 13 passed; `ruff --select F` on the changed files clean; import smoke imports; `scripts/check_roadmap.py` 0 errors.
- **Open, not changed here, for Larry:**
  - M2: local TTS rows have no price row, so the cost summary says "N calls have no price" on every install. A zero-price row for `local/kokoro-82m` and `local/qwen3-tts-0.6b-base` would close it; Larry's decision.
  - L2: a starting voice that is not in the catalog gives the app's picker a selection with no row.
  - L3: nothing checks that the configured voice exists; an unknown id boots and would be silent under `kokoro`.
  - L4: a blank `JARVIS_LOCAL_TTS_VOICE=` line stops the bot. An install that relied on the old default provider with a blank line booted before.
  - L5: a designed voice in state `failed` cannot be chosen by `set_voice`, because the switch never sends `/warm`.
  - L8: after a switch made by the voice tool, the app's picker is not told until reconnect.

**Not tested**

- No Mac, no real speech service, no audio. `fetch_service_voices` and the TTS client were run only against in-process fake servers shaped like `mortimer_speech.py`'s handlers.
- That a voice change lands between sentences in a running pipeline. What was run: pipecat's own `TTSService.process_frame` delivering the frame to a bare service, and a sentence in progress keeping its voice.
- Swift is not compiled and its tests were not run. The app's voice picker was not seen; what it shows when `current` is a raw voice id that is not in the catalog (for example `JARVIS_LOCAL_TTS_VOICE=bm_george` under `kokoro`) is unknown.
- `scripts/check_env.py` end to end (it calls Deepgram and other hosts).

**What Larry must do before merging**

- Check the running bot's `.env`: `JARVIS_TTS_PROVIDER` must be `kokoro`, `designed` or absent. `elevenlabs` now stops the bot at startup.
- Rebuild the app (`macos/MortimerHost/scripts/bundle.sh`).
- Listen: a normal turn, then switch voices by voice and from the picker, both directions, and once with the speech service stopped.
- After that the ElevenLabs key can be deleted from the vault (`python -m jarvis.vault rm ELEVENLABS_API_KEY`) and the account closed. Until then the stored key is ignored and harmless.

**Rollback:** revert the PR. No migration, no stored state.

**Files outside WS-44's Scope** (ROADMAP.md:178 puts the row-11 removals in scope, including `route_status.py`, `usage_watcher.py`, `config/model_prices.yaml`, `scripts/list_voices.py` and `scripts/probe_tts.py`; an earlier version of this list wrongly called those outside)

- `jarvis/bot/local_tts.py`: the voice change has to land in the TTS client.
- `jarvis/bot/pipeline.py` beyond the named lines: the `Runtime.voice_switcher` field, the `_voice_switcher` helper, the `voice/catalog` `current` value, and (review fix M1) a `failed` label argument on `_spawn_typed` plus the lock and task around `voice/set`.
- `tests/unit/test_speaker_gate.py`: its fake TTS class now stands in for the local speech client.
- `tests/unit/test_delegation_ack.py`: WS-42's Scope (ROADMAP.md:269), Codex's file. Two cases edited, as described above. No ROADMAP §4 conflict entry covers this edit. Larry is asked to accept it or have it recorded.

**Left as found, for Larry or the owning row**

- `services/mortimer-speech/README.md` lines 101-106 are stale (another session has that directory): "unset (or elevenlabs) is the rollback", "no default; refuses at startup if unset", and "`set_voice` does nothing".
- `sandbox/guest/prepare.sh:31` still exports `ELEVENLABS_API_KEY=sandbox-placeholder` (human-only path). Harmless: nothing reads it.
- `CLAUDE.md` two dated notes (the 2026-08-25 post-launch paragraph naming `sync_voices.py`, the 2026-08-19 `.env` note naming the key), `ROADMAP.md` §3's reservation text, `tests/evals/sub_agent_evals.py:136` (passes a key argument that `Settings` ignores) and `tests/fixtures/latency_sample.log`: not edited.
- The voice route ring has no "send again on change" hook (`voice/routes` is sent once, on connect), so none was called or built. After a switch the ring's voice detail and engine label, and the usage ledger's TTS model label, stay those of the starting provider until the next connect.
- Local TTS rows have no price row, so the ledger records them unpriced and the cost summary counts them as calls with no price. This was already so under `kokoro` and `designed`; it now applies to every install.

**Next:** larry: the four steps above, then merge at his discretion. claude: remove the `elevenlabs` extra from the two requirements files if Larry wants it; decide with Larry whether local TTS gets a zero price row.

## CI on PR #490 (2026-12-08, coordinating session)

- **`controller-tests` fails on this PR, and it needs a two-line change only Larry can commit.** `sandbox/artifacts.py:29` and `sandbox/tests/test_reviewed_fixtures.py:21` pin the sha256 of `tests/unit/test_status_providers.py` (`3e679ed5…`). This branch edits that test (it no longer expects an `elevenlabs` service; new hash `8691ec875040732cee2a86869102bf0a057e1894bb43f83b50410bac0237894e`), so two cases in `test_reviewed_fixtures.py` fail. `sandbox/**` is outside this row's scope and human-only. Checked in a throwaway checkout: `python -m unittest discover -s sandbox/tests` is 164 tests, 2 failures on this branch, and OK with both pins changed to the new hash. The patch was handed to Larry as a file. The test cannot be left unedited: it asserts the removed service is discovered.
- **`validate` fails on `next` itself** (`b31dd4ea`), at the ruff step, on four findings in `tests/unit/test_delegation_ack.py` lines 20 and 46 that arrived with #483. Not from this branch, not fixed here (WS-42's file).
- **Swift:** `macos/JarvisKit`, `ios/MortimerPhoneCore` and `shared/MortimerOrbRendering` passed, which is the first compile of this branch's Swift change. `macos/MortimerHost` was still running when this was written; it fails on `next` itself and on PRs that touch no Swift (#488, #489).
