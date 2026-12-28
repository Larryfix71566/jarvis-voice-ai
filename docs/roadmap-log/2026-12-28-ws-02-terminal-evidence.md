---
date: 2026-12-28
system: codex
rows: [WS-02]
prs: []
---

# Restricted Claude completion evidence

This PR on `codex/ws02-terminal-evidence-20261228` targets `next` under #601 (CX-47).


## Changes

The restricted-text parser accepts the compact fixture and successful result envelopes. It rejects contradictory, partial, tool-only or malformed evidence before projecting text or usage. The cleanup fixture waits for the SIGTERM-ignoring descendant's atomic PID signal, verifies group membership and confirms the leader has exited. The 50 ms communication timeout and production cleanup deadlines are unchanged.

## Offline evidence

The original parser accepted 18 invalid cases from the first regression set. A Linux Python 3.12 assertion runner with a local pytest fixture adapter executed all 75 test_subscription cases after the repair, including real synthetic POSIX subprocesses. All passed. The qualification and allowance suites also passed 61 and 110 cases respectively. The parser patch merged cleanly in a scratch three-way check with #600 at b097c47f and all 75 cases passed on that combination. No changes to CLI identity, launch, routing or the tool path.

## Remaining

CI should run the native pytest suites. The next reviewer should verify the pinned envelope shapes and repeat the descendant check on macOS. No live CLI, account or provider validation.
