---
date: 2026-12-27
system: claude
rows: [WS-40]
prs: []
---
# WS-40: the Claude CLI identity check runs once, not on every request

System: Claude. Session: https://claude.ai/code/session_01EHREETkc7G2Zg55R6zNrrs. This is package 1 of `MORTIMER_RELEASE_CLOSURE_PLAN.md` §10.9, dispatched to Codex on 2026-12-01 and not started. Larry, in this session, authorized Claude to take roadmap work mapped to Codex. No separate claim PR was opened.

## What changed

`_validate_native_receipt` in `jarvis/subscription_tools.py` started `claude --version` and hashed the whole binary for every new native session. It now reuses the last identity that passed while the binary's file is unchanged.

- Checked again when the resolved path, size, modification time or inode changes, as §10.9 asks. Also when the device or change time does, which §10.9 does not list.
- A failed check is never kept. Only an identity that passed the `CLAUDE_NATIVE_VERSIONS` check is.
- `claude_tool_runtime_identity` itself is unchanged and uncached. `scripts/verify_claude_developer_capability.py`, the identity comparison in `scripts/verify_claude_tool_receipts.py`, and `jarvis/subscription_readiness.py` call it directly, so they still read the binary each time.

## What this gives up (Larry accepts or declines)

- §10.9 expected a binary replaced with the same size, modification time and inode to go unnoticed until a restart. The change time catches that case, and a test covers it. A file system that does not update change times would not.
- If the configured `claude` is a small wrapper that starts another file, an update behind the wrapper is not noticed until the bot restarts. The version was asked on every request before.
- §10.9 names two scripts that need an uncached check. A third caller compares identities too: `scripts/run_model_use_development_pilot.py` does it through `_validate_native_receipt`, so its check during a run now rests on the file's state, not a new hash.

## Evidence

Linux container, Python 3.12, locked dependencies.

- Real CLI 2.1.291 (250 MB): the check took a median of 192 ms over ten calls (178 to 316). Kept, a median of 0.04 ms over 200. These are not Mac figures and not a voice-turn measurement.
- `tests/unit/test_subscription_identity_cache.py`: 11 new cases using a real script as the CLI, so the process start, file state and hash are real. Five deliberate breaks of the code each fail at least one case.
- Full `tests/unit tests/integration tests/ci` run with the other WS-40 and WS-05 test-isolation changes on this branch: 11,037 passed, 137 skipped, 0 failed, one teardown error that occurs only when the tests run as root (`owned_pilot_source`).
- `ruff check --isolated --select F` on both files: clean.

## Not covered

- The Mac. §10.9's check stands: `scripts/latency_probe.py` on ten voice turns before and ten after.
- With the pre-started session in use, this check already ran ahead of the turn, so the saving there is smaller than the figure above.

## Next actor

larry: accept or decline the trade-off above, merge into `next`, then the Mac check. This shares its branch with the WS-40 misnamed-tool fix and the WS-05 notifier change, in separate commits.
