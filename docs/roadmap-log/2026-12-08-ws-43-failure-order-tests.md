---
date: 2026-12-08
system: claude
rows: [WS-43]
prs: [486]
---
# WS-43: tests the review of the mid-stream failure fix asked for

System: Claude (sub-agent of Larry's Claude session, 2026-12-08). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

Branch `claude/ws43-failure-order-tests-20261208`, cut from `next` at `bb93c3ac`,
which holds the fix merged as PR #477. No PR yet. Follow-up to
`2026-12-07-ws-43-midstream-failure-order.md` after an independent review
(approve with nits, nothing blocking).

- **Change.** Tests only, plus one reworded comment. No behaviour change:
  `git diff` of `jarvis/bot/subscription_llm.py` has no non-comment line.
  `tests/unit/test_subscription_voice_failure_order.py` gains six tests, a
  fake word-timestamp TTS, a fake speaking output, and two rig options (the
  reply guard's mode, a processor after the TTS).
- **Correction to the merged log.** It says the audio frames leaving the
  HTTP-style TTS were already in order on the old handler. That held only for
  its three-delta input. With one complete streamed sentence and nothing after
  it, the TTS was still holding the sentence when the turn failed, and the
  old handler's audio left as fixed sentence, then `Only sentence.`, in one
  merged message. The fixed handler gives sentence, then fixed sentence, in
  two messages. `test_one_streamed_sentence_then_failure_is_heard_before_the_fixed_sentence`
  pins it, with the audio-order assertion first.
- **New tests, and what each did on the old handler.** The old handler was
  `git show 76646189:jarvis/bot/subscription_llm.py` placed in an export of
  this branch under `/tmp/ws43-followup/tree`, never in the worktree.
  - `test_one_streamed_sentence_then_failure_is_heard_before_the_fixed_sentence`:
    fails on the old handler at the audio order
    (`audio`, fixed sentence, `audio`, `Only sentence.`).
  - `test_midstream_failure_with_the_reply_guard_correcting` (guard in
    `correct` mode): one correction requested, fixed sentence untouched, order
    and message split as in `log`. Fails on the old handler (fixed sentence
    synthesized first).
  - `test_midstream_failure_through_a_word_timestamp_tts`: a fake TTS built
    with the flags pipecat's `ElevenLabsTTSService` passes
    (`push_text_frames=False`, `push_stop_frames=False`,
    `pause_frame_processing=True`) and a fake output that reports bot speaking.
    Messages are the partial reply, the fixed sentence alone, then the next
    reply alone; words leave in that order; two commit frames reach the
    aggregator, pipecat's own and the handler's, and the second changes
    nothing. Fails on the old handler (first message
    `First sentence. Sorry, that request failed. Please try again.`).
  - `test_interruption_right_after_the_failure_frames_leaves_the_next_turn_clean`:
    fails on the old handler (the merged message is unclassified).
  - `test_interruption_during_failure_handling_speaks_no_failure_sentence`:
    one start, one end, no fixed sentence, no error frame, the partial reply
    committed and classified as a successful turn's text. Passes on both
    handlers; the cancelled handler pushes nothing either way.
  - `test_whitespace_only_stream_then_failure_sounds_like_the_buffered_failure`:
    passes on both handlers. Whitespace deltas make `spoke` true, so the
    service does push end frame, fixed sentence, commit frame, which is not
    the buffered failure's own push order. What the test pins as equal to the
    buffered failure is everything after the service: the text synthesized,
    the speech frames leaving the TTS, the committed message and its
    classification, and the error frame. The next reply then commits alone.
- **Comment reworded** above the `LLMAssistantPushAggregationFrame` push. It
  said nothing else would commit the fixed sentence. That is true for a TTS
  that pushes the spoken text itself. With a word-timestamp TTS pipecat
  commits the sentence when its audio context ends, and the handler's frame
  then finds no open turn.
- **Evidence.** Linux, Python 3.12.3, pipecat 1.4.0, pytest 9.1.1,
  `NLTK_DATA=tests/fixtures/nltk_data`.
  - Old handler, `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/unit/test_subscription_voice_failure_order.py -q -p no:cacheprovider`:
    10 failed, 15 passed. Of the six new tests, four failed and two passed, as
    listed above. The other six failures are the ones the merged log names.
  - This branch, same command: 25 passed.
  - This branch,
    `python -m pytest tests/unit/test_subscription_voice_failure_order.py tests/unit/test_subscription_voice_streaming.py tests/unit/test_subscription_voice.py tests/unit/test_subscription_streaming.py tests/unit/test_voice_guidance.py tests/unit/test_local_tts_client.py tests/unit/test_interruption.py -q -p no:cacheprovider`:
    183 passed.
  - The four timing-sensitive new tests (word-timestamp, both interruption
    tests, guard correcting) were run ten more times in a row: 4 passed each
    time.
  - `python -m ruff check --isolated --no-cache --select F jarvis/bot/subscription_llm.py tests/unit/test_subscription_voice_failure_order.py`:
    all checks passed.
  - `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings.
- **Known limits from the review, not changed.**
  1. The handler's commit frame carries no presentation timestamp. On a
     word-timestamp TTS, a silence gap of more than about 0.35 s inside the
     fixed sentence's audio could release the frame early, committing a
     truncated sentence and prepending the rest to the next reply. Not run.
     Rare, and only on a turn that has already raised the source floor.
  2. A failure raised after the stream finished and `_streamed` was cleared
     still takes the old path, with the same frames as before the fix.
  3. With the guard in `correct` mode, a suppressed sentence plus a failure
     still triggers the automatic retry after "please try again". This
     predates the fix.
  4. Real ElevenLabs, the real transport with its clock queue, and the Mac
     were not run. The word-timestamp test uses a fake with ElevenLabs'
     constructor flags.
- **Rollback.** Revert this commit; it removes tests and restores the old
  comment wording.
- **Next.** Larry: review and merge into `next` at his discretion. Limit 1 is
  the one to decide on: stamping the commit frame would need the last word's
  timestamp, which the LLM service does not have.
