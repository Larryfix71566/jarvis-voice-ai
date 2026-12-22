---
date: 2026-12-21
system: claude
rows: [WS-17, WS-40, WS-44]
prs: [560]
---

# Run the real hearing loopback inside the release's JarvisKit suite

Under #558 and CX-42, this branch starts from `next` at `972826ab`. It repairs two release verification failures. No runtime code, default, timeout, credential or no-skip rule changes.

## What changed

- **Hearing case.** The JarvisKit gate skipped `testSyntheticHearingLoopback` because nothing supplied its server or fixtures, then correctly refused the release. `tests/evals/local_hearing_loopback.py --suite` now runs the complete JarvisKit suite against its real loopback server. The deployment uses that mode with the same clean environment.
- **Stricter gate.** Every existing check stays. JarvisKit must also show exactly one pass of the hearing case and exactly one record of all five events (ready, public, private, revoked, typed).
- **Assets.** The operator sets `HEARING_TEST_ASSETS`. A missing or incomplete directory stops the release before any build. The worker still checks each pinned digest and package version.
- **Roadmap line.** WS-40's `Where` on `next` gets the same correction #559 made on `main`. Without it, the roadmap check fails every PR into `next` since #553 merged.
- **Supervisor fixture.** Its synthetic settings select local hearing, so an empty Deepgram key is valid there. It never starts hearing. The runtime default is still Deepgram and still requires a key.

## Evidence

- The offline fixture test builds the live supervisor fixture without a request. It fails without the fix.
- The gate cases cover a missing, skipped, repeated and incomplete hearing result, a skip elsewhere, and a failed exit. Four of them fail if the new requirement is removed.
- The harness fails when Swift exits successfully without reaching the server.
- Codex's real loopback log from 20:28 EST meets both new hearing requirements and matches none of the gate's refusal rules.

This was tested on Linux with a stand-in for Swift. The complete JarvisKit suite has not yet run in this mode on the Mac.

## Next actor

larry: merge, then run the release. Set `HEARING_TEST_ASSETS`, and set `JARVIS_CLAUDE_SUBSCRIPTION_COMMAND` to production's configured CLI (2.1.291). An earlier run stopped on an unverified CLI version.
