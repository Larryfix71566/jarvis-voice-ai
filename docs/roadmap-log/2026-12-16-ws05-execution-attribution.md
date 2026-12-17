---
date: 2026-12-16
system: codex
rows: [WS-05]
prs: [540]
---

# Offline execution attribution

Under #531, the offline projection distinguishes requested profiles, selected routes, result metadata, supplied tool results, requests for tools and explicit guard refusals. The owner supplies opaque attempt identity and trusted catalogs. Unbound observations stand alone. Conflicting joins fail without copying private payloads. There is no operational capture or new durable state.

Evidence: 46 synthetic cases plus 77 existing model execution, deadline, limit and privacy tests passed offline (123 total, zero skips). Ruff and the roadmap checker passed. No live model or production acceptance is claimed.

Next: Larry decides merge to next. Codex must coordinate separate capture and ledger integration with existing owners before connecting this to live paths. No historic research attribution is inferred.
