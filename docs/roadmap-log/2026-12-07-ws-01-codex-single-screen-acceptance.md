---
date: 2026-12-07
system: codex
rows: [WS-01]
prs: []
---

Larry assigned the full WS-01 acceptance checklist to Codex and requested single-screen checks only for this session.

| Gate | Evidence on Dec 7 | Remaining |
| --- | --- | --- |
| Candidate identity | Installed checkout, deployment receipt and app metadata identified `adce505`. The signed executable SHA-256 was `a2ead7e3b7913bd9c8db73dc2a274298e62ce3bbc717c146f83d51bc8ee4f168`. The receipt dates to Nov 30. The configuration file changed Dec 2. The roadmap production line still named `7e8adc9`. | Reconcile the production line in the daily batch. Freeze the effective configuration with the final release candidate. |
| Display recovery | The Mac reported one built-in Retina display. The installed test bundle passed 26 supporting-display tests. The two previous native deployment failures, window visibility and dense-graph frame timing, passed on integration build `b31dd4e`. | Final-build result, graph and developer journeys, reconnection and multi-monitor recovery remain open. |
| Atlas | On the installed app, Knowledge → Knowledge Atlas showed fresh timestamps for memory, architecture, plan and runs. The graph displayed “No data”. Conversation navigation worked on return. All four corresponding authenticated local reads returned 200. Twelve installed Atlas tests passed. | Repeat on the final build and exercise changed sources, partial failures, expired authentication, reconnect and late replies. |
| Voice, sharing and accessibility | Seven installed sharing tests passed. The installed app was returned to Conversation with voice disconnected. | Real audio, approved transfer and accessibility journeys remain open. |
| Dependencies and privacy | 244 focused Python tests passed against installed source. The offline memory rollout fixture passed. On integration build `b31dd4e`, 275 JarvisKit tests passed, MortimerHost reported 810 tests with three skipped and zero failures, and 272 focused Python tests passed. A separate offline check of `jarvis.model_routing.route_carries` returned true for a subscription route with `approved_external` privacy and a request classified `local_only`. This conflicts with roadmap §5.1. The check used classification labels only and made zero provider calls. | Correct the shared routing guard, test rejection before external dispatch, and obtain the other workstreams’ outstanding live receipts. Keep protected payloads out of external probes. |
| Release closure | Rollback snapshot database hashes matched the manifest. Read-only SQLite integrity checks and the local restore check passed. | Prove restoration of data, preferences and loaded identities on the frozen candidate, obtain independent verification, and record five observed daily-driver days. |

Codex owns follow-up. The two tested revisions serve different purposes. No candidate was promoted, no production rollback was performed, and no daily-driver day was credited.
