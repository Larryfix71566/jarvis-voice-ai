---
date: 2026-12-29
system: codex
rows: [WS-32]
prs: []
---

# WS-32: Keep full roadmap cards within the 1 MiB console limit

This PR on `codex/ws32-snapshot-20261229` targets `next`.

Preserve the full Markdown in every card, all logs, checklist items, issues and provenance. Remove only redundant Owner and Where entries from the secondary fields map. Owner remains in card.owner. Branch and ownership history remain verbatim in card.details. The Swift console uses card.owner and details, and its topic, author and status filter keys remain indexed. Consumers that accessed those two optional map entries should use the canonical fields.

The merged roadmap has 45 cards. Default JSON for the card list fell from 925,904 to 896,396 bytes. Both existing size gates remain in force. A local replay passed the UTF-8 projection and display checks at exactly 1 MiB and refused the extra byte. All 45 cards survived the scratch projection with the 13 newly introduced logs. CI checks the full repository history, event projection and original strict snapshot-size assertion.

Merge before the #606 and #607 follow-ups to clear their inherited roadmap failure. Rerun full validation on next. Live Mac acceptance remains separate.
