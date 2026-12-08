---
date: 2026-12-07
system: claude
rows: [WS-44, WS-45]
prs: []
---
# WS-44: the plain designed voice no longer answers 200 with no audio; CI runs the Full Isolation tests

System: Claude (session configured for `claude-fable-5-2`), in Larry's Claude session on 2026-12-07. After #458 and #461 merged he asked for a review, and then: "correct the issues".

- **Problem found in the review of #458.** #458 fixed an empty model result only where Full Isolation is on. On the ordinary designed voice (`JARVIS_TTS_PROVIDER=designed`, no output effect) a zero-length result was still put on the queue as a chunk. The HTTP layer sends 200 on the first chunk whatever its length, so the bot received 200 with zero bytes. Reproduced before the change with the repo's fake model: the service returned 200 with 0 bytes for one and for two empty results, and the bot's own client (`LocalSpeechTTSService`) then requested only the primary voice and produced 0 audio bytes and 0 error frames. Nothing was spoken and no fallback ran.
- **Change, service** (`services/mortimer-speech/mortimer_speech.py`, the plain branch of `DesignedVoiceEngine`): a zero-length result is no longer put on the queue. With no chunk at all the existing code answers 500 "engine produced no audio", and the bot's existing retry asks for the Kokoro fallback voice. Empty results around real audio send only the audio. The Full Isolation branch that #458 changed is untouched.
- **Change, tests** (`tests/unit/test_mortimer_speech_designed.py`, 6 cases): the engine yields no chunk for empty results; the HTTP answer is 500 and the fallback voice still answers 200; empty results around audio send only the audio; and one case across the real boundary, the bot's client against this service, where the fallback voice speaks. Five of the six fail against the service as it was on `next` `7664618`.
- **CI coverage** (new `tests/unit/test_mortimer_speech_full_isolation.py`): `services/mortimer-speech/test_full_isolation.py` sits outside `tests/unit`, so the CI command (`pytest tests/unit`) never collected it; #458's own log says so. The new module re-exports those tests and fixtures, and one guard case fails if a case added to the service file is not collected. The service file is unchanged, and no workflow file is edited.
- **Log headers** (`docs/roadmap-log/2026-12-01-ws-45-phase1-diagnostics.md`, `…-ws-45-stdio-adapter.md`): the front matter the roadmap checker requires is added (`date: 2026-12-01`, `system: codex`, `rows: [WS-45]`, `prs: [452]`; both files were added by #452). The bodies are untouched. These two files have failed the `allowlist` job on `next` since #452. The 12-02 batch did the same for the WS-45 claim log.
- **Merge of `main`:** the branch merges `main` `5bff7b9`, which brings §0 rule 17, §5.1 and the Model Watch plan text (#460, #461) onto `next`. No conflicts.
- **Scope notes.** WS-44 (owner Claude) holds the speech service; Codex's slice in it is the Full Isolation output effect, and no Codex PR is open on the file. Outside WS-44's listed Scope: the two WS-45 log files, which are Codex's (headers only, at Larry's request).
- **Verified here (cloud sandbox, Python 3.12, fake model objects):** the six speech test files under `tests/unit` 122 passed (`test_mortimer_speech_designed.py` 35, of which 6 new; the new `test_mortimer_speech_full_isolation.py` 14); the service directory's own suite 13 passed; `tests/ci` 13 passed; CI's pyflakes command (`ruff check --isolated --select F …`) clean; `scripts/check_roadmap.py` 0 errors and 0 warnings where `next` `7664618` reports 2 errors; `scripts/check_allowlist.py origin/main...HEAD` passes. The full `pytest tests/unit` result is in the PR.
- **Not verified:** no Mac run, no real Qwen model, no audio played. Whether the real model ever returns an empty result on this path is unknown; the fix covers it if it does. The Swift suites are untouched by this change and were not run here.
- **Rollback:** revert the PR. The service change is one condition; the tests and the log headers have no runtime effect.
- **Left / next actor:** larry: merge at his discretion; on the Mac, the designed voice still needs its first run (WS-44 row).
