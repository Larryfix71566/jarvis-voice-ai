---
date: 2026-12-16
system: codex
rows: [WS-40]
prs: [538]
---

# WS-40 fixture scope correction

The scope in #530 names unit tests. Draft #537 also changed two values in the synthetic creator bridge integration fixture. Its mock provider and identity named a retired vendor. The initial run stopped before the downstream privacy and receipt assertions. Substituting a synthetic permitted gateway lets those assertions execute without weakening the refusal or changing the assertions. The 781 passing targeted cases included this module.

This amendment covers only those two fixture values. No runtime or status change is part of the amendment. Larry retains the decision to merge this scope correction before #537.
