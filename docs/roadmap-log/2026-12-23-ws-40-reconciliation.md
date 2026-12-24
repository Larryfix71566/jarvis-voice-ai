---
date: 2026-12-23
system: codex
rows: [WS-40]
prs: [580]
---

# CX-42 reconciliation for next

Larry requested conflict resolution after #579. Codex combined next at 66ba8cfd with main at 6a7eae03 on codex/ws40-reconcile-next-20261223.

Kept the enhanced subscription adapters, local voice and hearing, #578 qualification and the deletion of the Anthropic shim. Carried over the #553 refusals for retired providers, ambiguous API destinations, gateway overrides and redirects. Kept explicit third-party access subject to the existing policy. Repinned the combined catalog fixture in both locations. The models fixture still matches its next digest.

The scoped Linux run passed 247 subscription, allowance, qualification and catalog cases. One catalog discovery case could not import the OpenAI SDK. Separately exercised the billing test functions for subscription defaults and voice refusals under unset, legacy, direct_apis_disabled and subscription_only modes. All eight combinations passed. Both fixture digests matched. No live calls, account changes or production changes.

Full CI and Mac acceptance remain separate. Larry owns merge and promotion. Preserve both parents when integrating so main stays an ancestor.

## CI follow-up

The first roadmap run flagged the merged claim branch. Replaced its active reference with #579 and retained the implementation branch. The check then passed. The first full backend run found 89 failures among 10,527 passes and 132 skips. Ported the affected #553 test fixtures, including explicit synthetic endpoints, native adapter bindings and non-retired test profiles. Preserved the enhanced voice, privacy, and development checks. The fixture edits passed isolated Pyflakes checks. See the current PR checks for the rerun.
