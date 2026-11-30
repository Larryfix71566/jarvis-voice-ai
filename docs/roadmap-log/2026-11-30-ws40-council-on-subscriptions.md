---
date: 2026-11-30
system: claude
rows: [WS-40]
prs: [436]
---
# WS-40: the council seats subscription models

Larry, 2026-11-30: "no api for platforms where we already have a subscription established" and "establish the use of our subscriptions for the council as well". OpenRouter and SAYGM stay ("low cost api access so they should stay").

- **Problem:** the council admitted only profiles with an API key. The Claude and Codex subscription profiles carry no key, so they were never seated. The OpenRouter profiles that were seated were then refused by the council workload's `subscription` route. No member could run, with or without the OpenRouter key.
- **Change:**
  - `jarvis/model_routing.py`: `preferred_member_route` picks a member's own route, in this order: the Claude subscription (Anthropic profiles, when `JARVIS_SUBSCRIPTION_TEXT_ENABLED=1`), the Codex subscription (OpenAI profiles, only when its existing no-tools flag and capability receipt are set), else the profile's registry API endpoint. The protected route contracts still decide which routes a profile can take, so a Claude or Codex profile never gets a paid route. `resolve_member_route`, `member_route_for`, `member_route_available`, `member_route_rank` and `preferred_member_route_name` wrap it; none contacts a provider.
  - `jarvis/council/config.py`: `eligible_members` decides who can be seated. Routing off: key present, exactly as before. Routing on: the member resolves on its route (quality floor, privacy, access mode and key all checked), and subscription members come before API members. Tier 1 now tops up a thin proposer tier to `COUNCIL_MIN_PROPOSERS` from the tiers above, routed path only and never when the console narrowed membership: with the OpenRouter key set, tier 1's economy tier is one profile, so every tier-1 round used to be `council_too_small`.
  - `jarvis/council/council.py`: `_member_route` asks for each member's own route. `draft_candidates` uses `eligible_members` for proposers (planning workload for plans, council for reviews) and judges (council workload), with subscription judges preferred under the default cap.
- **What it seats** (real registry, worked out by the new tests, not a live round): no OpenRouter key: tier 1 = Sonnet 5 and Sonnet 5.5 proposing, Claude frontier judging; with the key: tier 1 = Gemini Flash plus a Sonnet proposing, Sonnet 5.5 and Grok 4.3 judging; tier 2 mixes Claude and OpenRouter.
- **Evidence:** `tests/unit/test_council_subscription_members.py`. See the PR for what ran in the cloud.
- **Not done here (follow-ups):** a Kimi subscription route (none exists; already listed under WS-40); seating Codex needs its no-tools flag and capability receipt set on the Mac; `mcp_servers/mcp_selfedit/logic.py` still refuses a planner whose `key_present` is false, which blocks naming a subscription planner by voice (outside this row's scope); the console's member picker still lists by key presence.
- **Mac check (next actor: Larry):** with `JARVIS_MODEL_ROUTING_ENABLED=1` and `JARVIS_SUBSCRIPTION_TEXT_ENABLED=1`, convene one council round (`POST /api/council/convene`, or a self-edit that fails validation twice). Expect at least two proposers and one judge to answer, and the round not to end `council_too_small`. Each round now spends subscription quota: about two to six Claude calls per tier-1 round.
