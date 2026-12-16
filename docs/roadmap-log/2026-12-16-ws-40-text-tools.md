---
date: 2026-12-16
system: codex
rows: [WS-40]
prs: [526]
---
# WS-40 · Subscription-only text supervisor

Depends on the WS-40 assignment in #525. Larry authorized the narrow repair and a dependent draft, with no merge or activation by Codex.

## What changed

The text supervisor can use the existing Claude subscription tool client in explicitly approved direct mode. It checks the supervisor route, rejects fallback routes and uses the existing exact tool receipt. A turn shares one native session, closes it on failure or cancellation, and keeps the existing dispatch and duplicate-call checks. The normal registry has no implicit permission to send tool results. The host must classify both the input and the returned data.

The live fixture starts only time, notes and reminders against disposable data. It exposes four operations, suppresses persistent memory and verifies the original clock, note search and reminder outcomes. The note test also checks that the write happens exactly once and precedes the search.

## Verification

All three live tests passed on the Mac with no skips. The run used the pinned Claude Code 2.1.291, Sonnet 5.5 through the existing supervisor workload, a verified subscription login with usage credits off and no paid API credentials. A preflight without the exact receipt failed closed. The normal verifier then established the four-tool receipt, including isolation and cleanup checks. No local receipt, account data or credentials are committed.

All 425 focused regression tests passed without skips, including 19 new supervisor checks. The initial sandbox blocked three Unix socket tests. The complete rerun allowed local sockets. Ruff, the roadmap checker and git diff --check passed.

## Remaining work

Larry controls merge and any rollout. The new client is opt-in. Production, voice and deployment policy are unchanged. The existing live pytest marker still requires RUN_LIVE=1. A fresh environment needs its own matching tool receipt and independently verified subscription and overage settings. The ordinary deploy script still excludes live tests.

For the three live checks, use an isolated checkout and database with the approved CLI and native tool gates. The existing verification script can consume the menu recorded in pytest's temporary tool-menus directory. Do not enable live mode until account and billing eligibility are verified.

```sh
RUN_LIVE=1 python -m pytest -v -rfEs --tb=short -p no:cacheprovider tests/integration/test_orchestrator_live.py
python -m pytest -q -rfEs --tb=short -p no:cacheprovider tests/unit/test_subscription_supervisor.py tests/unit/test_orchestrator.py tests/unit/test_orchestrator_voice.py tests/unit/test_model_call_site_inventory.py tests/unit/test_subscription_retirement.py tests/unit/test_selective_provider_access.py tests/unit/test_model_routing.py tests/unit/test_subscription_allowance.py tests/unit/test_subscription_tools.py tests/unit/test_subscription.py tests/unit/test_subscription_capability.py
```
