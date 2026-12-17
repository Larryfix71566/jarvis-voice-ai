---
date: 2026-12-17
system: codex
rows: [WS-27]
prs: [541]
---
# Paired transcription runner

Codex, Larry's 17 December isolated reconciliation dispatch. The #541
worktree started at 5aeb0b7c. Local merges a8aff91e and 49571b67 brought in
main 5d4b1cc3 and next 20430c6a. Both trees matched Git's trial merges.
The ASR harness was byte-identical after reconciliation. Runtime code matches
next. No conflict resolution, rewritten history or shared numbers.

The offline controller in tests/evals/local_asr_paired.py binds split
metadata, segment order and bytes, references, synthetic oracles, variant
digests, environment commitment, seed, timeout and trial cap. It groups
the existing paired schedule by window. A private, locked ledger records
each reservation before decoding. A crash after reservation counts as an
abandoned attempt and prevents automatic retry. A failed, unsafe, cancelled
or timed-out slot stops the comparison. Each trial gets a fresh in-memory
test store. Receipts exclude audio, transcript, tool arguments and state.
The summary keeps incomplete attempts and withholds paired differences
unless all slots finished. Its bootstrap resamples whole cases.

## Evidence

93 focused tests passed after synchronization. The same suite plus 37
controller checks passed (130 total). This includes a fabricated two-arm
1,000-slot replay in three windows of 400, 400 and 200. A deliberately
wrong number on one case in all five repetitions gave the expected five
slot errors and a one percentage point difference. Separate tests exercise
a wrong final state, unauthorized and premature effects, duplicate calls,
private routing, isolation loss, timeouts, concurrent access and restart.
The synthetic scores say nothing about the quality of a recognizer.

## Handoff

The sealed material stayed closed. The controller accepts prepared fixtures
and injected async test adapters only. The existing 60-case screen retains
its own entry point. Keep pre-segmented recognition separate from #546's
cold native replay, which measures a different condition.

Codex still needs an isolated host that verifies assets and split provenance,
binds the approved ledger to a single run, enforces actual windows, kills
unresponsive workers and applies resource limits. The file checksum detects
accidental drift and does not protect against rollback by the host. Independently
freeze expected tool calls, exact state and timing annotations and prove the
model and decision adapters on development controls first. Larry's comparison
set, caps and final dispatch remain open. No held-out inference, physical
microphone, live provider, installed acceptance or release change.
