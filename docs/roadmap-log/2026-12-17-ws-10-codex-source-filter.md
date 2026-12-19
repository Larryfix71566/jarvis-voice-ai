---
date: 2026-12-17
system: codex
rows: [WS-10]
prs: [549]
---

# WS-10 · Offline privacy and source trial

Claim #548 (CX-40) on main `df221f54`. Enhanced base `4228210e`. Codex froze 24 synthetic cases at `cfa72195` before implementing the helper and tests at `5f8aaba3`. Fixture SHA-256 is `327f0e22a8748c90f85eaca66157db7c8f956794701d065b9f6eba204177832a`. Codex wrote the scenario templates, randomized the choices and order, and first read the generated rows after scoring. This is internal evidence, not independent validation.

## Evidence

- Unmodified #544 inputs in user-only and paired modes yielded 20/20 exact source decisions. Only cobalt, the correction to jade and the future default silver qualified in each mode. The assistant reply was always ineligible.
- The new set yielded 24/24 exact decisions including twelve positive preferences and twelve exclusions. The first run (133 tests) took the project name from the input. The final harness supplies separate synthetic host context and checks foreign projects. No fixture or expected result changed.
- Six added tests exposed unsafe continuations of prior turns. The helper now requires a verified conversation start or a narrow neutral acknowledgement. It screens both raw and normalized inputs and verifies host identity, consent, revocation and the precise fact or observation before simulated use. Unsupported and unresolved cases abstain.
- All 155 focused tests passed under Python 3.12 with the repository test setup and also without it. Network, subprocess and SQLite operations were blocked in these checks. Counting fakes recorded zero extraction calls for rejected sources and zero classification calls for rejected proposals. No rejected payload reached fake staging, writes, receipts or logs. Pyflakes, roadmap and whitespace checks passed locally.

## Boundary and next decision

The helper accepts a limited English grammar for chart color, theme, units and summary length. It can miss valid preferences in longer conversations. The harness supplies trusted source metadata. It does not establish speaker identity or privacy in a live app. The trial does not evaluate a model, modify #543 or #544, process real history, change shared policy or prove B9 live rollout readiness.

Stop at the offline boundary. Larry retains the merge and integration decisions. Any later runtime work needs separate ownership of the affected paths and independent evidence for real admission, privacy and recall.
