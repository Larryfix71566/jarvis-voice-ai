---
date: 2026-12-27
system: claude
rows: [WS-40]
prs: []
---

# WS-40: a tool called by its bare name no longer loses the answer

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. Branch: `claude/epic-lamport-wfp9rh` into `next`, from `9f77a014`. It starts from `origin/next` and does not merge `origin/main`, as in CX-42.

Follows the item left open in [the 12-24 session fixes](2026-12-24-ws21-ws41-session-fixes.md): at 12:28:13 Opus 5.5 called `delegate_task` without its gateway prefix, and the gate ended the turn. Larry, 2026-12-27: "continue work on Mortimer".

## Cause

The CLI advertises `mcp__mortimer__delegate_task`. When the model writes `delegate_task`, the CLI answers the model with "No such tool available", never contacts Mortimer's gateway, and lets the model try again. Mortimer read the same event first and ended the whole turn. Observed on the real CLI, 2.1.290 and 2.1.291, against a fake model on localhost.

## What changed (`jarvis/subscription_tools.py`)

- An exact advertised tool name without its prefix is left to the CLI's own error. The call is never staged, published or run. The corrected call goes through every existing check.
- Limits: two per native session, each counted against the 32-call cap. A third ends the turn as before.
- The turn still fails if the CLI answers such a call with anything but an error, or finishes without reporting one.
- Any other name is refused as before: built-in tools, unknown tools, another server's prefix, different capitals.
- New log line `native_tool_misnamed tool=<name>`, without arguments or call id.
- CLI arguments, tool menus and the protocol id are unchanged, so existing receipts still match.

This applies to every agent on the Claude tool route, not only voice.

## For the reviewer

This is a safety gate, and the 12-24 log asked for its own review. The question to settle: is it acceptable to rely on the pinned CLI refusing the bare name? If a CLI ever resolved it, the gateway would still not run it, because no call is staged. The request would wait until the session's deadline instead of failing at once. A new CLI version should pass the replay below before it joins `CLAUDE_NATIVE_VERSIONS`.

## What was run

- `python tests/evals/misnamed_tool_replay.py /path/to/claude`, real CLI, fake model on localhost, no account or inference: 12 of 12 on 2.1.291 and on 2.1.290 (Linux builds).
- 18 new cases in `tests/unit/test_subscription_tools.py`; 7 fail without the change, the others pin refusals that must stay.
- `tests/unit`, `tests/integration` and `tests/ci` on Linux with Python 3.12: 11,020 passed, 137 skipped, 0 failed. One session-teardown error: the container runs as root, so `.pyc` files get written into a read-only source fixture. The same assertion fails on unchanged `next`.
- `ruff --select F` on the changed files and `scripts/check_roadmap.py`: clean.

## Not done

- Not run on the Mac or with a real model. Whether Opus corrects the name after the CLI's error is likely but unproven; if it does not, Larry hears its reply instead of losing the turn.
- In a streamed reply, a line such as "One moment" said before the bare call may be said again with the corrected one.

## Next actor

larry: review or merge into `next`; it reaches the Mac with the next release. Then look for `native_tool_misnamed` in the bot log.
