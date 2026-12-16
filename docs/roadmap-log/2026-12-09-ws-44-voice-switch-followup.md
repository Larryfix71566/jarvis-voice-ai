---
date: 2026-12-09
system: claude
rows: [WS-44]
prs: [507]
---
# WS-44: voice switch follow-up: one queue for every switch, the app told, zero-price rows for local speech

System: Claude Fable 5.2, an author sub-agent of Larry's Claude session. Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws44-voice-switch-followup-20261209`, cut from `origin/next` at `37f221ab`. PR #507.

## Why

An independent review of #490 (the cloud speech path removed, `VoiceSwitcher` added) left four findings open. Larry said on 2026-12-10 at 02:04 UTC to close the remaining issues. The coordinating session read that as covering the price rows for local speech, which he had been asked about. This log's author did not see Larry's message; it was relayed by the coordinating session.

1. The `set_voice` tool called `VoiceSwitcher.switch` outside the lock that the app's `voice/set` handler held. The reviewer started a slow tool switch to `jarvis` and then a fast `voice/set` to `daniel`. The last `voice/current` said `daniel` and the voice in use was `jarvis`.
2. The app was not told after a switch made through the tool. It was not told either when a switch raised on the `voice/set` path.
3. Three things could be broken without a test failing: the cancel of an in-flight switch at disconnect, the `voice_set_handler_failed` log label, and a cancellation that arrives while the settings frame is being pushed.
4. Every sentence spoken by the local speech service was written to the usage ledger with no price, so the cost summary said that N calls have no price.

## What changed

- **`jarvis/bot/voice_switch.py`:**
  - `VoiceSwitcher.switch` takes a lock that belongs to the switcher. The lock is made on first use. Every caller waits in the same queue in arrival order, so the later of two overlapping switches is applied last.
  - Pushing the settings frame and recording the new voice are one shielded step (`_apply`). A caller cancelled during that step waits for it to finish, still holding the lock, and then passes the cancellation on. A cancellation that arrives earlier, while the speech service is being asked, stops the switch and changes nothing.
  - `build_set_voice_tool` takes an optional `announce` callable. The handler calls it after a switch that happened. A refusal announces nothing. If `announce` raises, the handler logs `voice_current_send_failed` with the error's class name and returns the same sentence.
- **`jarvis/bot/pipeline.py`:**
  - `send_voice_current(transport, voice_switcher)` is the one sender of `voice/current`. Before this change the message was built inline in the `voice/set` handler. The handler and the tool now both call this function. It reads the switcher's current id when it builds the message.
  - `build_pipeline` passes that sender to `build_set_voice_tool` as `announce`. `build_pipeline` already had the transport, so nothing was added to `Runtime`.
  - On the `voice/set` path, a switch that raises now sends `voice/current` with the unchanged id and re-raises. `_spawn_typed` then logs `voice_set_handler_failed` as before.
- **`config/model_prices.yaml`:** two rows, `local/kokoro-82m` and `local/qwen3-tts-0.6b-base`, each with `unit: chars` and `usd_per_1k_chars: 0.0`. The comment says that local synthesis has no per-call charge and that the zero says nothing about electricity or hardware. The file's earlier comment said that text-to-speech has no row; that sentence is replaced.

## What differs from the brief

- The first commit kept an outer lock in `run_session` (`voice_set_lock`). The review of PR #507 showed it broke the arrival order this log claims, and a second commit removes it (see the review section below).
- The tests for 3(a) and 3(b) pass on `origin/next`, because the code there is correct and only the tests were weak. They were shown to fail under the reviewer's two mutations instead (below).

## Evidence

Linux sandbox, Python 3.12.3, from the worktree root. `T` stands for `PYTHONDONTWRITEBYTECODE=1 NLTK_DATA=$PWD/tests/fixtures/nltk_data /home/claude/venv/bin/python -m pytest -q -p no:cacheprovider`.

- **New tests against `origin/next` sources** (the two source files and the price file put back to `origin/next`, the new tests kept):
  - `T tests/unit/test_voice_switch.py -rf`: `6 failed, 45 passed`. The six:
    - `TestSerialisation::test_a_slow_tool_switch_does_not_overtake_a_later_switch` (finding 1).
    - `TestSerialisation::test_switches_apply_in_arrival_order` (finding 1).
    - `TestSerialisation::test_cancel_while_the_frame_is_pushed_keeps_state_in_step` (finding 3c).
    - `TestHandler::test_tool_announces_the_current_voice_after_a_switch` (finding 2).
    - `TestHandler::test_tool_announces_nothing_when_nothing_changed` (finding 2; fails there because the argument does not exist).
    - `TestHandler::test_a_failed_announcement_does_not_change_the_answer` (finding 2; same reason).
  - `T tests/integration/test_bot_wiring.py -k "test_voice_set_does_not_hold_up_the_microphone or test_registered_handlers_accept_pipecat_params" -rf`: both failed.
    - `test_registered_handlers_accept_pipecat_params` failed because no `voice/current` followed the tool's switch.
    - `test_voice_set_does_not_hold_up_the_microphone` timed out at its new step 3, where no `voice/current` followed a switch that raised.
  - `T tests/unit/test_cost_report.py -rf` with the price file at `origin/next`: `1 failed, 6 passed`. `test_local_speech_is_priced_at_zero_not_left_unpriced` failed with `assert (None == 0)`.
- **Mutations of the changed tree**, one at a time, each run with the two integration tests above:
  - Teardown cancel loop removed (`for typed_task in list(typed_tasks): typed_task.cancel()`): `test_voice_set_does_not_hold_up_the_microphone` failed with `[] == [30.0]`. The 30-second lookup had not been cancelled. This is 3(a).
  - `failed="voice_set_handler_failed"` removed from the `_spawn_typed` call: the same test timed out waiting for that label. This is 3(b).
  - `send_voice_current` removed from the `except` block: the same test timed out waiting for the fourth `voice/current`.
  - The lock removed from `VoiceSwitcher.switch`: the same test failed at step 4 with the frames in the order `designed:jarvis`, `bm_daniel` where `bm_daniel`, `designed:jarvis` was expected.
  - `announce=None` in `build_pipeline`: `test_registered_handlers_accept_pipecat_params` failed.
  - With no mutation: `2 passed`.
- **After the change:**
  - `T tests/integration/test_bot_wiring.py tests/unit/test_voice_switch.py tests/unit/test_local_tts_client.py tests/unit/test_typed_turn_pipeline.py tests/unit/test_ws_transport.py tests/unit/test_cost_report.py tests/unit/test_costs_api.py tests/unit/test_usage_ledger.py tests/unit/test_usage_watcher.py -rfE`: `222 passed`.
  - `PYTHONDONTWRITEBYTECODE=1 NLTK_DATA=$PWD/tests/fixtures/nltk_data /home/claude/venv/bin/python -m pytest tests/unit -q -rf -p no:cacheprovider`: `9741 passed, 142 skipped, 106 warnings, 1 error, 583 subtests passed in 457.00s`. No test failed. The one error is `ERROR at teardown of test_build_websocket_transport_wraps_the_fastapi_transport`, which is known in this sandbox (it runs as root).
  - `/home/claude/venv/bin/python -m ruff check --isolated --no-cache --select F` on the two source files and the three test files: `All checks passed!`
  - `python -c "import jarvis, jarvis.config, jarvis.cli, jarvis.runlog, jarvis.bot.pipeline"`: exit 0.
  - `python3 scripts/check_roadmap.py`: `roadmap check: 0 errors, 0 warnings`.
- **Price rows, by reading:**
  - The labels are the ones `jarvis/bot/providers.py` records: `tts_usage_labels` returns `("local", "kokoro-82m")` or `("local", "qwen3-tts-0.6b-base")`. `UsageMetricsObserver` writes the row with `unit="chars"` (`jarvis/bot/usage_watcher.py`).
  - A zero price is not read as missing. `compute_cost` tests the row (`if not entry`), and a row with keys is not empty. `jarvis/costs_api.py` and `scripts/cost_report.py` count a call as unpriced with `reported_cost IS NULL AND computed_cost IS NULL`, and a stored `0.0` is not NULL.
  - `jarvis/model_budget.py` and `scripts/run_model_use_pilot.py` also read the price file. Both need the token-price keys, which the new rows do not have, so both treat these rows as they treated no row.
  - No test pins the set or the count of price rows. Nothing under `config/generated/` and nothing in `jarvis/status/` reads the price file.

## Not tested

- No Mac. No real speech service: every answer from it is a fake in the tests. No audio was produced or heard.
- The Swift app was not built or run. Its handling of a `voice/current` that it did not ask for was read, not observed:
  - `macos/JarvisKit/Sources/JarvisKit/AppMessage.swift:686` decodes the message.
  - `macos/JarvisKit/Sources/JarvisKit/JarvisClient.swift:564-565` sets `currentVoice` to its value. There is no check that a `voice/set` was pending.
  - The picker is a `Binding` whose getter reads `client.currentVoice` and whose setter sends `voice/set` (`macos/MortimerHost/Sources/MortimerHost/Console/TopBarView.swift:234-237`); whether SwiftUI calls the setter when the same row is picked again was not established. By that reading the picker follows a tool switch, and the app holds no selection of its own to reconcile.
- The real `FramePusher` and pipecat task under cancellation. The shielded step is tested with a fake push that records the frame and then waits.
- Whether the order of two `voice/current` messages can change inside the real transport. The tests use a fake transport that records messages in call order.
- The cost summary against Larry's own `data/costs.db`.

## Known and unchanged

- Local speech rows already in the ledger keep their empty cost. The ledger computes a cost once, when the row is written. The summary for the current month will go on counting those earlier rows as unpriced.
- A caller cancelled during the shielded step waits for the push to return. If the pipeline's queue never accepts the frame, that task waits until the event loop closes.
- The speech-to-text ledger row is still recorded as `deepgram/flux-general-en` with a price. This change did not touch it.

## Next

- Larry: push the branch and open the PR into `next`.
- Larry, on the Mac: ask for a voice by speech and see the Voice menu move to it. Pick a voice in the menu while the speech service is stopped and see the menu return to the voice in use. Ask for the cost summary after a few spoken sentences and check that the count of unpriced calls does not grow.
- Larry to decide: whether the earlier local speech rows in the ledger should be set to zero as well. That is a change to stored data, which this branch does not make.
- Claude's daily batch folds this log after merge.

## Independent review of the first commit, and the second commit (2026-12-10)

Reviewed by a separate Claude Opus 5.5 sub-agent that did not write the code; an earlier review attempt on Claude Fable 5.2 stopped at a usage limit and left no findings. Verdict: APPROVE WITH NITS, nothing that can hang or break the voice loop or teardown.

- **Medium, fixed in the second commit.** The outer `voice_set_lock` made a later `voice/set` wait outside the switcher's queue, so a `set_voice` call that arrived after it went in first. The reviewer's run through the real `run_session` (voice/set jarvis, then voice/set daniel 0.05 s later, then the tool asking for a third voice 0.05 s after that) left `daniel` in effect while the Supervisor had confirmed the third voice. The outer lock is removed. The replies need no lock: `send_voice_current` reads the switcher's state when it sends. A new step 4b in `test_voice_set_does_not_hold_up_the_microphone` sends two `voice/set` messages and a tool call in that pattern and requires them to apply in arrival order; with the outer lock put back it fails (pushes `bm_daniel, bm_daniel, designed:jarvis` instead of `bm_daniel, designed:jarvis, bm_daniel`).
- **Low, fixed in the second commit.** A push that fails after its caller is cancelled was reported by asyncio as "Task exception was never retrieved", with the exception text. The switcher now reads the outcome and logs `voice_switch_apply_failed error_type=<type>` only. New test `test_a_push_that_fails_after_the_caller_is_cancelled_is_logged_by_type`; it fails on the first commit.
- **Comments corrected.** Two comments in the `voice/set` handler said the app shows an optimistic choice; by the Swift reading above it shows only what the bot reports.
- **Low, not changed.** If a `set_voice` tool call is cancelled after its voice has changed, it raises and the app is not told until the next `voice/current`. The window is the duration of the push, which with the real pipeline queue (`PipelineTask.queue_frame` onto an unbounded queue) does not suspend.
- **Nit, not changed.** With only zero-priced speech rows the cost summary reads "the biggest line is tts at 0.00"; that wording predates this change.
- **Second commit, coordinating session (Claude Opus 5.5):** full `tests/unit` 9742 passed, 142 skipped, 1 error (the same `test_ws_transport.py::test_build_websocket_transport_wraps_the_fastapi_transport` teardown error); the nine voice and cost test files 223 passed; the microphone test 5 of 5; `ruff --select F` clean; import smoke ok.
- **The reviewer's own numbers on the first commit:** full `tests/unit` 9741 passed, 142 skipped, 1 error (the known root-only teardown error); nine voice and cost test files 222 passed; the microphone test 10 of 10; 9 of 10 mutations killed, the survivor being "outer lock removed", which the new step 4b now kills. Teardown with a push that never returns took 0.118 s (app path) and 0.045 s (tool path).

