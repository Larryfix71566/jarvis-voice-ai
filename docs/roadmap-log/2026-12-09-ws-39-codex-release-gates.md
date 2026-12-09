---
date: 2026-12-09
system: codex
rows: [WS-39]
prs: [497]
---

Under CX-34, Codex compared the status-provider fixture with its last reviewed version at `6d7322f`. The only change removed the retired cloud speech provider from expected IDs and asserted the exact remaining service-credential names. The sandbox and its independent test now pin those reviewed bytes. Snapshot admission still rejects a one-byte edit or a moved fixture. The local acknowledgement wiring test binds its existing pytest fixtures by assignment. A speech failure-handler comment describes the timestamp behavior without naming a removed provider.

On the Mac, the four affected test modules passed 36 tests and 17 subtests. Repository-wide Pyflakes passed. A recording Claude client received the public synthetic turn once, and received zero calls for confidential retained memory or local-only input. Deployment and the 22 live personality criteria remain open.
