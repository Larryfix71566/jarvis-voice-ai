---
date: 2026-12-28
system: codex
rows: [WS-01]
prs: [604]
---

# Personal financial questions and follow-ups

This PR on `codex/ws01-financial-turns-20261228` targets `next` under #601 (CX-47).


## Changes

Apply the CX-43 account rule to personal transaction questions without requiring an account number. Keep a session-local follow-up flag across typed and spoken input, including local decoder refusal before context insertion. The weak index retains no session or transcript. An unrelated user turn clears the flag. Withhold protected history, structured results and tool replies to private questions before projection, preserving source labels and existing identifier redaction.

## Synthetic evidence

Before the repair, the last-deposit, direct-deposits and paycheck probes reached the simulated dispatch boundary unchanged. A local Python 3.12 replay after the repair exercised the actual typed-turn function, ordinary aggregation and account withholding with SDK and transport stand-ins. Ten mixed private turns produced zero dispatches and three subsequent ordinary turns produced three. A separate holder did not inherit private context. All 45 new synchronous cases and 123 existing sensitivity cases run by the local adapter passed, including the routing fixture. No real personal data or provider calls.

## Remaining

CI runs the complete pytest suites with Pipecat and the recording client. The expressions cover tested English phrasings, not every possible paraphrase. Larry can verify mixed hands-free and typed turns on the Mac using synthetic questions after review. No provider, policy configuration or voice changes.
