---
date: 2026-12-01
system: codex
rows: [WS-27]
prs: [447]
---
# WS-27 Option 2: chart renderer and result adapter

- Claim: #444. From the same replay states as #443, render up to 365 days of BTC closes, 84-day high/low, 200-day average, provisional low, retests, reversals and rule firings. The chart labels fixing dates in UTC, marks missing segments without joining them, and distinguishes lines by stroke as well as color.
- The result adapter supplies chart-first media content for the existing v1 schema and exactly the same cutoff, figures, stance and next condition in a text fallback. It returns “No fresh call” when data or freshness evidence is unavailable. It does not host files or grant authorization. The caller must supply an already authorized loopback graph image URL and keep content on the intended local UI path. Nothing is routed to models or enabled on the Mac by this PR.
- Evidence: 27 focused tests on the Mac (11 foundation, 16 chart and adapter), Ruff F checks, roadmap checker and diff check. Inspected the 960×540 synthetic PNG. Schema, stale and missing cases, relative recovery conditions and unsafe URL refusal tested offline. No real price or chart files in git.
- Next actor: Larry merges after review/checks. Next claim coordinates the authenticated graph delivery hook and exact typed/voice request registration with the owners of those files; then the Mac check verifies correct rendering without Inspect, VoiceOver, live text fallback and unchanged protected/approval behavior. Daily Brief, live price and native workspace are separate.
