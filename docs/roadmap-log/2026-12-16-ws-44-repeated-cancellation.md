---
date: 2026-12-16
system: codex
rows: [WS-44]
prs: [516]
---

# WS-44 · Keep a pending voice change ordered through repeated cancellation

Larry authorized this follow-up to [#507](https://github.com/Larryfix71566/jarvis-voice-ai/pull/507) alongside the [scope claim #515](https://github.com/Larryfix71566/jarvis-voice-ai/pull/515). Codex session "Mortimer Mac checks and voice cancellation follow-up", December 16. Branch `codex/ws44-voice-cancel-20261216` integrates `next` at 9aae0062, `main` at f708846d and #507 at ce26e551. Claude's branch stays unchanged.

A second cancellation could interrupt the wait for a shielded settings push. The caller then released the lock and a later request overtook the old one. With a suspended synthetic push, the last submitted voice and the switcher's recorded voice differed in 10/10 repeated-cancellation trials before the fix. No mismatch occurred in 10 single-cancellation controls.

The caller now retains the lock until the apply task finishes, even if cancelled again. It still checks for a late failure, logs only its type and propagates the original cancellation. No timeout changes. An indefinitely stalled push can still delay its waiters.

## Evidence

- The regression failed at the blocked assertion on #507 and passed with the fix. The test imports the frame type before starting the timed wait to avoid measuring initial module load.
- The patched isolated copy had 0/10 mismatches for one cancellation and 0/10 for two. Pipecat 1.4.0 queue_frame and FramePusher with synthetic frames preserved state and order in 100/100 trials on both versions.
- Integrated Mac branch, Python 3.12.13, offline locked dependencies, synthetic local services. 388 passed, zero skips and two deprecation warnings in 56.51 seconds. Command follows.

```sh
python -m pytest -q -rs -p no:cacheprovider tests/unit/test_voice_switch.py tests/unit/test_cost_report.py tests/unit/test_local_tts_client.py tests/unit/test_tts_providers.py tests/integration/test_bot_wiring.py tests/unit/test_tts_ab.py
```

Larry decides merges after #515 and #507. If the dependency changes, revalidate on that revision. Live audio, app picker acceptance and deployment remain separate. No service, account, model or configuration changed for this fix.
