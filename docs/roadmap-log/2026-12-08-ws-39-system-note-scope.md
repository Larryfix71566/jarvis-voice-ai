---
date: 2026-12-08
system: claude
rows: [WS-39]
prs: [485]
---
# WS-39: the "[system] note" tone line is narrowed to what §5.1 covers

System: Claude Fable 5.2, the coordinating session of Larry's Claude session that began 2026-12-07, acting on an independent reviewer sub-agent's finding. Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Why.** #478 (merged 2026-12-08 03:26 UTC, before its review finished) added this line to `TONE_PLAYFUL`: "When a [system] note has you tell the user something, say it plainly, with no joke." The review found it reaches further than ROADMAP §5.1 allows ("fixed approval, error/status and privacy semantics prevail"). #478's log said the key-health notes are "the only ones that say 'Tell the user'". That is wrong: the due-reminder note says the same words (`jarvis/bot/reminders_watcher.py:34-35`), and these also have the model speak: late background results (`jarvis/agents/delegate.py:352-357`), the connect greeting (`jarvis/bot/pipeline.py:982-983`, `jarvis/notices.py:100-101`) and the reply-guard correction note (`jarvis/voice_workflows.py:83-90`). As merged, the line tells the playful model to drop humor on reminders, late results and plausibly every greeting, which is ordinary conversation and what WS-39 exists for.
- **Change.** The line now reads: "When a [system] note has you tell the user about a key, service or model problem, an approval or a refusal, say it plainly, with no joke." Nothing else in `jarvis/prompts.py` changes. `TONE_PLAYFUL` goes from 1,345 to 1,399 characters (230 to 241 words), under the 1,479 ceiling. `SUPERVISOR_PROMPT` goes from 14,104 to 14,158 characters; its sha256 pin in `tests/unit/test_orchestration_prompt.py` (a WS-42 file, also Claude's row) is re-pinned to `e3f3499a000dfb515afa1dc324d088b6b1a8876e6296a5fbbc3abdd23b2d942e`, and the pinned wording in `tests/unit/test_prompts.py` follows.
- **From the same review, no change needed:** voice tool receipts do not depend on the system prompt text (`jarvis/subscription_tools.py:256-280` checks the model, the CLI binary, the argument list with a `<system-prompt>` placeholder and the tool schemas), so neither #478 nor this PR needs receipts regenerated on the Mac. The silent notes (interruption, filtered phrase, decline) do not tell the model to speak, so the line does not make it relay them. The formal prompt was byte-identical across all 16 template combinations.
- **Evidence** (cloud container, Python 3.12.3, on `next` `b31dd4ea` plus this change): the seven test files that build or pin the Supervisor prompt: 248 passed; `ruff check --isolated --select F` on the three changed files: all checks passed; `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings. The reviewer's full `pytest tests/unit` on #478's head: 9,383 passed, 141 skipped, 1 error (the known root-only teardown error).
- **Not tested.** How the model behaves under either wording: no model was called.
- **Next.** larry: redeploy the bot; a reminder, a late result and the greeting may be witty again, while a key or service problem, an approval and a refusal should come out plain.
