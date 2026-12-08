---
date: 2026-12-07
system: claude
rows: [WS-39]
prs: [478]
---
# WS-39: the playful tone stays out of approvals, status, privacy and relayed system notes

System: Claude (a sub-agent of Larry's Claude session that began 2026-12-07 wrote the wording and the tests; the account's usage limit stopped it before it committed, and the coordinating session, Claude Fable 5.2, verified and committed its work). Session: https://claude.ai/code/session_01EHREEWP49cWouJTX4gp9RZ

- **Why.** ROADMAP.md §5.1 (Larry, approved 2026-12-06): "Tone applies to ordinary conversation; fixed approval, error/status and privacy semantics prevail." Read against `next` at `76646189`:
  - `TONE_PLAYFUL` (`jarvis/prompts.py`) contained none of "privacy", "sensitive", "status", "approv" or "[system]".
  - Several operational lines are not canned audio. They are `[system]` notes put into the model's context, and the model words them under the playful prompt: the key-health notes (`KEYHEALTH_TEMPLATE`, `KEYHEALTH_RECOVERED_TEMPLATE`, the only ones that say "Tell the user"), the filtered-phrase note (`DROP_NOTICE`), the decline note (`DECLINE_NOTE_TEMPLATE`) and the interruption notes. The approve turn (`APPROVE_TURN_TEMPLATE`) is a user-role turn with no `[system]` prefix, so the "approvals" item below covers it, not the note rule.
  - "previews and confirmations" was in the text but not among the pinned test strings.
- **Change, `TONE_PLAYFUL` only.**
  - Before: `- No humor at all for failures and errors, previews and confirmations, anything that spends, sends, deletes or changes something, safety, health or money worries, or when the user sounds stressed, upset or in a hurry. Those get the plain answer.`
  - After: `- No humor at all for failures and errors, previews and confirmations, approvals, status reports about your own systems (keys, services, models, what is running), privacy or sensitive information, anything that spends, sends, deletes or changes something, safety, health or money worries, or when the user sounds stressed, upset or in a hurry. Those get the plain answer.` plus one new bullet: `- When a [system] note has you tell the user something, say it plainly, with no joke.`
  - `TONE_PLAYFUL` goes from 1,133 to 1,345 characters and from 196 to 230 words. `SUPERVISOR_PROMPT` goes from 13,892 to 14,104 characters.
  - `PERSONA_FORMAL`, `PERSONA_PLAYFUL`, `apply_personality`, `build_supervisor_prompt` and every other prompt constant are untouched.
- **Files outside WS-39's Scope.** `tests/unit/test_orchestration_prompt.py` (a WS-42 file; WS-42 is also Claude's row): the sha256 and length of `SUPERVISOR_PROMPT` pinned there are re-pinned (`38f69d87…` → `946be44f…`, 13,892 → 14,104), and the comment now says the pin is updated only for a deliberate, logged edit to the playful tone or the Supervisor text. The pin exists to catch accidental drift from orchestration work; this is a deliberate tone edit. `tests/unit/test_orchestration_fast_path.py` imports the hash and needed no edit.
- **Tests added (`tests/unit/test_prompts.py`).** The new strings and "previews and confirmations" are pinned; the formal prompt contains none of the tone text; the formal templates' bytes do not move with the tone; code-built spoken lines carry no tone text (this pins construction, not how the model behaves); `TONE_PLAYFUL` has a length ceiling of 1,479 characters (its new length plus 10%).
- **Evidence** (cloud container, Python 3.12.3, the pinned environment, run by the coordinating session on the final tree):
  - `PYTHONDONTWRITEBYTECODE=1 /home/claude/venv/bin/python -m pytest tests/unit/test_prompts.py tests/unit/test_config.py tests/unit/test_orchestration_prompt.py tests/unit/test_orchestration_fast_path.py -q -p no:cacheprovider`: 160 passed (149 on the unchanged tree, the author's baseline).
  - Every test file that names `SUPERVISOR_PROMPT`, `build_supervisor_prompt`, `TONE_PLAYFUL` or `PERSONA_PLAYFUL` (`test_brief_tool`, `test_model_catalog`, `test_orchestration_fast_path`, `test_orchestration_prompt`, `test_orchestrator`, `test_prompts`): 225 passed.
  - `len(TONE_PLAYFUL)` = 1345; `len(SUPERVISOR_PROMPT)` = 14104, sha256 `946be44f8ace29fefedf313ac6d5951d111a14b65192460c645540afc5cd3c51`, computed from the edited source.
  - `ruff check --isolated --select F` on the three changed files: all checks passed.
  - After rebasing onto `next` `30ba5f81`: those six files plus `tests/unit/test_config.py`: 248 passed; `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings.
- **Not tested.** How the model actually behaves under the new wording: nothing was spoken and no model was called. The Mac. Full `pytest tests/unit` on this branch (CI on the PR is the first full run). Any open branch that also pins or edits the Supervisor prompt will need the new hash.
- **Rollback.** `JARVIS_PERSONALITY=formal` restores the pre-WS-39 prompt without a code change; or revert this PR.
- **Next.** larry: redeploy the bot (no app rebuild), then try a few questions, including one that triggers a status or approval line, and confirm it comes out plain.
