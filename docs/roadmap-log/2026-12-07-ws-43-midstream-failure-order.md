---
date: 2026-12-07
system: claude
rows: [WS-43]
prs: [477]
---
# WS-43: what is said, and committed, when a streamed voice turn fails mid-reply

System: Claude (sub-agent of Larry's Claude session, 2026-12-07). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws43-midstream-failure-20261207`, cut from `next` at `76646189` and rebased onto `30ba5f81`. PR #477.

- **Defect, reproduced before any source change.** With streaming on, a turn
  that fails after text was pushed sent `TTSSpeakFrame` (the fixed failure
  sentence) inside the open response. A new test file drives the real
  `SubscriptionVoiceLLMService`, `ReplyGuard` (mode `log`), `TranscriptLogger`,
  a real pipecat `TTSService` subclass, and the real assistant aggregator over
  the pipeline's `PolicyBoundContext` and `VoiceSources`. Deltas were
  `"First sentence. "`, `"Second one. "`, `"And an unfinished ta"`, then the
  fake stream raised. Observed on unchanged source:
  - Text handed to the TTS for synthesis, in order: `First sentence.`,
    `Sorry, that request failed. Please try again.`, `Second one.`,
    `And an unfinished ta`. The fixed sentence overtook a complete sentence as
    well as the tail, because pipecat's sentence aggregator was still holding
    `Second one.` while `ReplyGuard` held the tail.
  - One assistant message was committed:
    `First sentence. Second one. And an unfinished ta Sorry, that request failed. Please try again.`
    It was classified `confidential` / `unclassified-voice-source` (UNKNOWN),
    the session floor went from `approved_external` to `confidential`, and the
    prefix `_close_turn` had registered was left unused.
  - The frames leaving this TTS were already in the order partial text, then
    fixed sentence: pipecat's base `TTSService` plays one audio context to its
    end before the next. So the wrong order was observed at the TTS input and
    in the committed message, not in the audio frames of this HTTP-style TTS.
- **Change** (`jarvis/bot/subscription_llm.py`, `process_frame` failure
  handler, lines 495-531, plus one import). When text was streamed this turn
  (`self._streamed` non-empty, read before `_close_turn` clears it) the
  handler now pushes `LLMFullResponseEndFrame`, then the `TTSSpeakFrame`, then
  `LLMAssistantPushAggregationFrame`; `finally` skips its end frame in that
  case. The end frame makes `ReplyGuard` and the TTS release the held text
  and commits the partial reply as its own message. The last frame commits
  the fixed sentence as a message of its own; with that frame removed, a test
  run showed the next reply committed as
  `Sorry, that request failed. Please try again. Recovered.` (UNKNOWN).
  When nothing was streamed the handler pushes exactly what it pushed before.
  The cancellation branch is unchanged. No config key, prompt or other file
  changed.
- **After the change**, same input: synthesis order `First sentence.`,
  `Second one.`, `And an unfinished ta`, fixed sentence. Two assistant
  messages: the partial text, classified `approved_external` exactly as the
  same text from a successful streamed turn, and the fixed sentence alone.
- **The fixed sentence is still unclassified, as before.** A buffered failure
  today commits `Sorry, that request failed. Please try again.` as its own
  assistant message, classified UNKNOWN, and raises the floor to
  `confidential`. The mid-stream case now does the same, by request, so the
  floor still rises after any spoken failure. Registering the fixed sentence
  with the source policy would be a separate change.
- **Stale comment corrected** (`_close_turn`, lines 315-321). It said an
  UNKNOWN message makes the subscription route refuse the next turn. Tested
  with the route `resolve_model_route("voice_supervisor")` returns: the turn
  after an UNKNOWN assistant message reached the native client. With the
  `subscription_without_carry` fixture (the rule before 2026-11-24) the same
  turn raised `ModelRouteError` and no request was sent.
- **Evidence.** Linux, Python 3.12.3, pipecat 1.4.0, pytest 9.1.1, pytest-asyncio
  1.4.0, `NLTK_DATA=tests/fixtures/nltk_data` as CI sets it.
  - Before the fix, new file against an export of `76646189`:
    `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/unit/test_subscription_voice_failure_order.py -q -p no:cacheprovider`
    gave 6 failed, 13 passed. The six are the five `test_midstream_failure_*`
    tests and the `midstream-failure` case of
    `test_one_response_start_one_end_and_metrics_stop_on_every_path`.
  - Before the fix, the five existing files named below: 146 passed.
  - After the fix, the same new-file command: 19 passed.
  - After the fix,
    `python -m pytest tests/unit/test_subscription_voice_streaming.py tests/unit/test_subscription_voice.py tests/unit/test_subscription_streaming.py tests/unit/test_voice_guidance.py tests/unit/test_local_tts_client.py -q -p no:cacheprovider`:
    146 passed. Neither existing test file was edited.
  - `python -m ruff check --isolated --select F jarvis/bot/subscription_llm.py tests/unit/test_subscription_voice_failure_order.py`
    (ruff 0.16.1): all checks passed.
  - `python3 scripts/check_roadmap.py`: 2 errors, 0 warnings on the original base `76646189` (the two
    inherited WS-45 log headers); after rebasing onto `next` `30ba5f81`, where #464 fixed them:
    `roadmap check: 0 errors, 0 warnings`.
  - After the rebase the coordinating session re-ran the new file with the five existing files and
    `tests/unit/test_interruption.py`: 177 passed. It also ran the new file against the unchanged
    handler: 6 failed, 13 passed, the same six.
  - Full `pytest tests/unit`: not run on this branch (the author's run was cut off by the account's
    usage limit). CI on the PR is the first full run.
- **Streaming with the local TTS provider** (test only):
  `test_streamed_reply_through_the_local_speech_client` runs a successful
  streamed turn through the real `LocalSpeechTTSService` against the fake
  speech server from `tests/unit/test_local_tts_client.py`. Each sentence was
  one `/synthesize` request, in order, and its 400 bytes of audio left before
  the next sentence's.
- **Not tested.** The real Claude CLI and a real mid-stream CLI failure. Real
  audio, the Mac and the native client. ElevenLabs or any websocket,
  word-timestamp TTS: the test TTS and `LocalSpeechTTSService` both let
  pipecat push the spoken-text frames, and whether the commit frame can pass
  the last word frames of a word-timestamp service in the transport's clock
  queue was not run. `ReplyGuard` in `correct` mode with a mid-stream failure.
  The transport output and the RTVI observer, which are not in the test
  pipeline. A failure raised after the stream finished and `_streamed` was
  already cleared (a failed `close_request` at the end of a turn, or
  `run_function_calls` raising) still takes the old path; telling it apart
  needs a per-turn flag set in `_process_context`, outside this change.
- **Rollback.** Revert this commit. The handler returns to pushing the fixed
  sentence inside the response; streaming stays behind
  `JARVIS_VOICE_STREAMING_ENABLED`, off by default.
- **Next.** Larry: review and merge into `next` at his discretion. On the Mac,
  with streaming on, force a failure after the first sentence and listen to
  the order with the TTS actually in use. Decide whether the fixed sentence
  should be registered with the source policy so a spoken failure stops
  raising the floor.
