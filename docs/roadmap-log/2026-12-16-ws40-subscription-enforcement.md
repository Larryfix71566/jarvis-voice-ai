---
date: 2026-12-16
system: codex
rows: [WS-40]
prs: [537]
---

# WS-40 subscription enforcement

Under #530 and CX-37, routing rejects paid fallback profiles before credential or catalog lookup. The transport checks retired vendor names, direct and resolved models, automatic selection and request overrides, including on injected clients. Clients reject redirects. Explicit first-choice APIs for other vendors still follow the existing policy.

The new regression cases exposed 22 failures in the first 23 checks. An initial broader run also identified positive test fixtures that depended on retired API names. Those cases now use synthetic allowed models to exercise their original assertions. On the Mac, 781 targeted tests passed with no skips and two dependency warnings. The inventory classified 34 of 34 model call sites. Tests used isolated fixtures and no paid calls.

Larry owns the merge into next and release decision. This patch does not enable live verification, change production settings, verify provider overages, or remove separate speech and search services.

The first combined offline run with #535 passed 10,373 cases and failed the concurrent route snapshot assertion. An independent reader holding the empty preferences database reproduced the unresolved initial route. The fixture now initializes the database before exposing its path. The same reader then left the correct snapshot intact. All 53 route refresh and billing guard cases passed. No assertion or timeout changed.

The two synthetic creator bridge labels in the integration suite are covered separately by scope amendment #538.
