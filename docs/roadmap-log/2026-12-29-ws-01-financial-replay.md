---
date: 2026-12-29
system: codex
rows: [WS-01]
prs: []
---

# WS-01: Keep earnings, ACH and deposit follow-ups local

This PR on `codex/ws01-financial-turns-20261228` targets `next`.

Extend the personal-finance classifier and structured field detection at the existing CX-43 boundary. Cover private pay, bonuses, spending, ACH credits and debits, net amounts, senders and withholding, preserving ordinary educational and unrelated requests.

The ca5c4392 replay failed 18 of 44 cases. The local classifier and tool replay after the patch passed all 44 and 61 synchronous cases passed, with overlap. The new suite exercises the typed and spoken paths against the offline recording client, including cross-input follow-ups and public controls. No live data. English rules cover the tested forms and cannot establish arbitrary paraphrase coverage.

Next, verify the recording-client cases in CI and rerun on merged next. The existing WS-32 size failure needs its own repair under #605. Larry retains Mac acceptance.
