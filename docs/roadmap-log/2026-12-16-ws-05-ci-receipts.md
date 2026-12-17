---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [529]
---
# WS-05 · Isolate public receipt tests on Linux

Follow-up to #528, under #527. GitHub job 153966743653 failed seven public-parent cases at the receipt path check. Linux used the checkout receipt directory captured before the pilot fixture rebound the source root. The Mac path under /private/tmp had concealed that mismatch.

The test now opens the original publisher under a private temporary root and restores the frozen source binding before inspecting the pilot or evaluating evidence. It checks the published file's 0600 mode. The production path policy, validator, model transport and test selection are unchanged.

In a second worktree outside /private/tmp, forcing the old Linux fallback reproduced seven failures at line 1062. The same eight cases passed after the change. Both affected modules passed together with 149 passed and no skips in 35.13 seconds. Ruff F, the roadmap checker and git diff --check passed. No model calls.

Larry retains the merge. Deploy only a merged next revision after all required gates pass.
