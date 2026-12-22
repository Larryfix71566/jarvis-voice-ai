---
date: 2026-12-22
system: claude
rows: [WS-04, WS-17]
prs: [563]
---

# Stop the phone card fixture waiting on a child its owner has killed

Larry asked for this fix on 2026-12-22 after the test stopped a release of `next` at `d9c1715d`. The test file is in WS-04's scope (Codex). No open pull request into `next` touched it when this branch was cut.

## Cause

`test_review_native_combined_publication_denial_fences_only_terminal_failure` failed in 3 of 8 isolated runs on the Mac with `bounded card fixture mailbox timed out`.

A terminal authority failure makes the v4 child close its channel. The native owner then sends TERM at once and KILL 250 ms later. The fixture's `close()` ran only when the whole test ended, and needed that child to write a `closed` file. In traced runs the gap from fence to `close()` was 226 to 238 ms in passes and 247 to 260 ms in failures. A killed child cannot write the file, so `close()` waited 5 seconds and failed. The owner behaved as designed.

## What changed

Only `tests/unit/test_phone_remote_authority_service.py`:

- After an observed v4 fence, teardown waits for the owner to exit by itself with a nonzero status. The owner exits only after it confirms the child was reaped.
- Without a fence, and always on protocol 3, the child must still write `closed`. No timeout was raised and no test was skipped.
- A new test calls `close()` only after the owner has killed the child. It fails every time with the old teardown.
- A second new test checks that missing or wrong confirmation still fails.

## Remaining limit

Tests that send more requests after a fence still need the child to answer within the owner's 250 ms window. Those requests took about 8 ms each when traced.

## Next actor

larry: merge into `next`. The release then needs the new `next` commit. Production was not touched.
