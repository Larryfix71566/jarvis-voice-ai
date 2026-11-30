---
date: 2026-11-30
system: claude
rows: [WS-42]
prs: []
---
# WS-42: single-specialist fast path (closure plan §10.4 row 5)

- **Change:**
  - New flag `JARVIS_ORCHESTRATOR_FAST_PATH` (off by default, read only with `JARVIS_ORCHESTRATOR_ENABLED` on; reserved in ROADMAP §3). With both on, the voice menu is `delegate_task`, `hand_off`, then the usual tools. One specialist, one task: `delegate_task`, no routing call. Two or more specialists or dependent steps: one `hand_off`.
  - `jarvis/prompts.py`: `SUPERVISOR_PROMPT_FAST_PATH` and `FAST_PATH_INTRO`, built by exact swaps (intro, rules 1, 2, 4, 11); `build_supervisor_prompt(fast_path=)`. `SUPERVISOR_PROMPT` is byte-identical (golden sha256 test).
  - `jarvis/bot/tool_schemas.py`: optional `hand_off_schema` after `delegate_schema`; every existing menu unchanged.
  - `jarvis/bot/pipeline.py`: registration and menu follow the flag; logs `orchestrator_mode mode=...` per build and `voice_fast_path agent=<name>` per fast-path call.
  - WS-42 design gets section 9a; WS-42 scope and `.env.example` extended.
- **Evidence:** new `tests/unit/test_orchestration_fast_path.py`; new fast-path tests in `tests/integration/test_orchestration_wiring.py` (single-specialist turn makes no routing call, two-specialist turn hands off both steps, routing failure starts no work, specialist failure is reported without re-routing, fast-path flag alone changes nothing). CI on the PR is the run of record.
- **Not done here:** nothing proved on the Mac. Mac check: set both flags, produce a new voice tool receipt for the new menu (WS-40 receipt folder), then time a one-specialist turn (`voice_fast_path`) against a two-specialist one (`hand_off_decision`). Not verified: the voice model's tool choice and the end-to-end saving. The pre-started orchestrator CLI is not built.
