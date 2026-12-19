---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [542]
---

# Per-attempt evidence capture registration

The proposed adapter links #540 to the existing executor event interface in synthetic tests. Its first use remains isolated. It cannot enable live capture or alter routing.

Evidence at next `6eadd499`: admission and policy checks can fail before the first event, callbacks can carry text, tool results describe prior context, and completion precedes the final cancellation check. WS-40 #537 also changes the executor. The claim keeps that file outside scope.

Next: Larry decides the registration on main and #540 on next. After both merge, Codex implements the bounded adapter and tests on the registered branch. No implementation or acceptance result is claimed here.
