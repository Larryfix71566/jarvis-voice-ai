---
date: 2026-11-29
system: claude
rows: [WS-40]
prs: []
---
# WS-40: the native bridge accepts a second tool call from one assistant reply (day-1 item A)

- **Change:**
  - `jarvis/subscription_tools.py`: the CLI sends one assistant event per content block, so a second tool call in one reply used to hit `self.pending` and be refused. Calls are now staged and published as one batch when the assistant message ends (a different event type, a different message id, `message_delta`/`message_stop`, the first gateway request, or end of stream). Results for the whole batch go back in one continuation, in call order.
  - Kept refusals: unknown tool, bad id, repeated id, bad arguments, the 32-call cap, identical name plus arguments, and a new call while an earlier published batch still awaits results.
  - Each refusal logs one line, `native_tool_refused condition=<name> tool=<name|unknown>`. No arguments or ids are logged.
  - `jarvis/bot/subscription_llm.py`: a failed voice request still pushes the error frame and now also pushes a `TTSSpeakFrame` with `VOICE_REQUEST_FAILED_SPOKEN` (new constant in `jarvis/prompts.py`). No model is in that path.
- **Evidence:** new unit tests in `tests/unit/test_subscription_tools.py` and `tests/unit/test_subscription_voice.py`. See the PR for what ran in the cloud and what did not.
- **Not done here:** nothing proved on the Mac. Mac check: one request needing two specialists should give one spoken answer, two `subagent_done` log lines and no voice errors. No new config key.
