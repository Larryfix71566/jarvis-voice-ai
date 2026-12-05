---
date: 2026-12-05
system: codex
rows: [WS-44]
prs: [458]
---
# WS-44: preserve fallback when Full Isolation receives no source audio

- **System and session:** Codex, GPT-6 Astra Pro; Larry's 2026-12-05
  "Proceed with Mortimer development" continuation, with Astra sub-agents
  for investigation, implementation and separate internal validation.
- **Branch and authority:** `codex/ws44-full-isolation-20261202`, targeting
  `next`, under the existing Full Isolation claim. Started from `next`
  `e3317a0100b7c6efd3e1bd3e557f5f318a7cc589` and merged current `main`
  `1bb52eb7a3ea80d894ae97104ac2b7f6f009cf79` before source edits.
- **Problem:** an empty model generation still reached the effect flush.
  A synthetic HTTP reproduction returned 200 with a 9,600-byte silent tail,
  despite receiving no source samples. This prevented the existing client's
  pre-audio failure/fallback path from being selected. The reproduction used
  fake model/effect objects; it was not a real Qwen or native-pitch run.
- **Change:** Full Isolation now skips zero-length source chunks and requires
  at least one source sample before flushing. No results or only empty
  results produce the existing generic 503 response, with no effect tail.
  The test is sample count, not amplitude: valid silent samples and short
  utterances buffered entirely until flush remain supported. The ordinary
  designed-voice branch and Kokoro are unchanged.
- **Executed evidence:** before the source repair, the new regression suite
  had 3 failures and 10 passes; the three missing-source cases reproduced
  the incorrect 200 response. After the repair, the contained suite passed
  13/13. The focused combined command below passed 71/71 with no skips on
  Linux/Python 3.12.16, pytest 9.1.1 and pytest-asyncio 1.4.0. Service tests
  use injected fake models; the isolated run excludes unrelated backend
  autouse fixtures. A separate nonauthor sub-agent reproduced the failure
  and validated the fix, cancellation after first PCM, synthetic pitch-pipe
  framing/error handling, and process cleanup. This is internal Codex
  validation, not a formal cross-system review. Scoped Ruff F checks
  (0.16.1) and `git diff --check` passed.

  ```bash
  python -m pytest --confcutdir=tests/unit \
    services/mortimer-speech/test_full_isolation.py \
    tests/unit/test_mortimer_speech_service.py \
    tests/unit/test_mortimer_speech_designed.py \
    tests/unit/test_design_voice.py -q
  ```

- **CI context:** the contained Full Isolation tests are not selected by
  hosted CI's `pytest tests/unit` command, so they were explicitly run
  above. `scripts/check_roadmap.py` still reports exactly the two inherited
  WS-45 missing-front-matter errors in `2026-12-01-ws-45-phase1-diagnostics.md`
  and `2026-12-01-ws-45-stdio-adapter.md`; both files are unchanged. These
  failures also occurred in the original #456 run
  `46805431923`, job `143202150582`. Current-head hosted results are reported
  in the PR rather than inferred from that historical run.
- **Evidence limits:** no Mac playback, native helper compilation, real
  inference, live latency, or automatic bot fallback run in this session.
  Pipecat is not installed in this test environment. Direct synthetic HTTP
  checks verify the 503 contract and the separate Kokoro endpoint. No
  installed voice, model controller, configuration, private data, model
  assets, deployment, service restart, or acceptance checkbox changed.
- **Remaining / next actor:** Larry: review and merge at his discretion;
  the local Mac session: verify the reply/fallback and interruption behavior
  with the installed assets before any activation decision. Claude's daily
  batch can fold this log after merge. WS-45 log repairs remain outside this
  slice.
