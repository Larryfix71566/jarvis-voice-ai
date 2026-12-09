---
date: 2026-12-09
system: codex
rows: [WS-01, WS-05]
prs: [495]
---

Codex removed Claude's subscription privacy exception under CX-33. On the original voice frame probe the public, retained-memory and local-only cases each invoked the recording client once. After the change the counts were 1, 0 and 0. The probe used synthetic source bindings, blocked network/subprocess access, and made no provider calls. Voice startup, tool continuations and background workloads use the same shared guard. Protected or unclassified retained history makes that session unavailable over Claude. The guard does not downgrade sources or substitute another model.

**Separate WS-05 follow-up — SAYGM.** Larry chose to track this separately. A catalog-confirmed confidential SAYGM endpoint can still receive a confidential workload if explicitly selected. Before any use with protected records, reconcile its catalog trust with roadmap §5.1 and verify the boundary at dispatch with synthetic public, confidential and local-only cases. The Claude change does not close this gate.

Production configuration, the voice preset, and the installed application were untouched. This evidence concerns the subscription boundary only. WS-39 live approval and the release decision remain open.

The Mac passed 438 focused tests. Candidate and unchanged next each had 199 passes, four skips and the same 34 failures across integration and evaluation tests. The controller check also found an existing reviewed-fixture hash mismatch on next.
