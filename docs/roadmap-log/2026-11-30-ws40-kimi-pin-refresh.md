---
date: 2026-11-30
system: claude
rows: [WS-40]
prs: [439]
---
# WS-40: refresh the reviewed-fixture pin after PR 438

- **Problem:** PR 438 (Kimi council route) edited `tests/unit/test_status_providers.py` to add `kimi-subscription` to the expected providers. That file's sha256 is pinned in `sandbox/artifacts.py` (`REVIEWED_TEST_FIXTURES`) and `sandbox/tests/test_reviewed_fixtures.py` (`FROZEN_FIXTURES`), so `controller-tests` fails on `next` since PR 438 merged.
- **Change:** the pin for that one file only, `1c92bfa5…dcee05a` to `3e679ed5…5405812`. Larry approved it on 2026-11-30 at 17:26 UTC ("Update the pin"). Same kind of refresh as commit 53e0a16.
- **Evidence:** `python3 -m unittest sandbox.tests.test_reviewed_fixtures` passes locally (3 tests). See the PR for CI.
- **Left:** the Mac check for the Kimi route in the PR 438 log file. Next actor: Larry.
