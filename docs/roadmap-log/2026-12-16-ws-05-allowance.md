---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [520]
---
# WS-05 · shared subscription allowance checks

Larry authorized this draft in parallel with the scope claim in #517. Merge that claim on `main` before this change on `next`.

The shadow allowance keeps ChatGPT and Codex estimates in one pool per account, workspace and plan. It checks independent reset windows, a protected balance and explicit eligibility. Missing, stale or conflicting evidence blocks new holds. Unresolved work stays charged until a newer reading explicitly reconciles it.

## Verification

176 tests passed, including concurrent reservations, stale readings after an outage, reconciliation, budget preflight, routing and call-site inventory. No tests skipped.

`python -m pytest -q -rs -p no:cacheprovider tests/unit/test_subscription_allowance.py tests/unit/test_model_budget.py tests/unit/test_model_budget_preflight.py tests/unit/test_model_call_site_inventory.py tests/unit/test_model_routing.py`

In an isolated copy of `next` at `714a5eac` with all three offline changes, 349 tests passed with zero skips. This included the cloud speech guard. The only warning was the existing Pipecat import of deprecated `audioop`.

## Remaining work

Larry and the WS-05 owner can review the accounting policy. A trusted snapshot source, one shared owner, durable accounting and independent billing checks remain prerequisites for any runtime use.
