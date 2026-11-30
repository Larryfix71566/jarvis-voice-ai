---
date: 2026-11-30
system: claude
rows: [WS-40]
prs: [438]
---
# WS-40: a Kimi subscription route for the council

Larry, 2026-11-30: "no api for platforms where we already have a subscription established" and "establish the use of our subscriptions for the council as well"; then "Build both". This is the Kimi half: the council can seat Kimi through the Kimi Code CLI on Larry's Kimi plan, never the paid Moonshot API.

- **Problem:** PR 436 seated Claude and Codex subscription members. Kimi had no subscription route, so the only way to reach it was an API, which Larry's rule rules out.
- **Change:**
  - `jarvis/subscription.py`: a gated Kimi text runtime, built like the Codex one. It runs the installed `kimi` CLI (2.8.1 only) in print mode with `--output-format stream-json`, a text-only agent file (`tools: []`), an empty skills directory, telemetry and self-update off, and the same credential-free child environment. The CLI takes a prompt only in argv, so the prompt goes there, capped at 200 KB; a prompt starting with `/` is refused. The parser accepts exactly one assistant answer and refuses any tool call, tool result, error or unknown event.
  - Two gates, as for Codex: `JARVIS_KIMI_SUBSCRIPTION_NO_TOOLS_VERIFIED=1` and `JARVIS_KIMI_SUBSCRIPTION_CAPABILITY_RECEIPT` naming a receipt that matches this exact binary, model, invocation, agent file and child environment. `JARVIS_SUBSCRIPTION_TEXT_ENABLED=1` is needed too.
  - `scripts/verify_kimi_subscription_capability.py` writes that receipt: it runs the installed CLI against a loopback mock provider from a throwaway Kimi home (no sign-in read, no quota spent), once normally and once with a hostile tool call that would create a canary file.
  - `jarvis/model_routing.py`: route `kimi_subscription` (protected contract: subscription billing, provider kimi, text only, no endpoint or credential), tried after Claude and Codex in `MEMBER_ROUTE_PREFERENCE`. The council seats it only when all three switches are set. The contract accepts the `moonshotai/` identity prefix the registry uses.
  - Config: route in `config/model_access.yaml`, endpoint `kimi-subscription` (human tier) in `config/model_endpoints.yaml`, profile `kimi-subscription` (mid tier, model `kimi-code/kimi-for-coding`) in `config/model_profiles.yaml`, seeded catalogue file.
  - Status, readiness, model-sync pins and the voice route tool know the new route.
  - **Codex gate fix:** the council now also requires `JARVIS_SUBSCRIPTION_TEXT_ENABLED=1` before seating Codex, because the Codex client already refused to run without it; a council could seat a Codex member whose every call failed.
- **Evidence:** `tests/unit/test_kimi_subscription.py` (parser, argv, prompt delivery, receipt drift, gates, clean child environment, routing and council seating, receipt-script helpers), the updated `test_council_subscription_members.py` fixture and `test_status_providers.py`. See the PR for what ran in CI.
- **Not tested:** nothing has run against a real Kimi binary. The CLI facts (argv-only prompt, stream-json events, agent-file format, `KIMI_CODE_HOME`) come from reading the published 2.8.1 package. The model alias `kimi-code/kimi-for-coding` is a guess at what `kimi login` sets up.
- **Known limits:** the prompt is visible in the process list while a call runs; Kimi keeps a session record under `~/.kimi-code`; MCP servers or hooks in Larry's own Kimi config are not covered by the receipt (it uses a throwaway home); the receipt proves the CLI sends no tools to a mock provider, not account access; Node is not pinned.
- **Mac check (next actor: Larry):** install Kimi Code CLI 2.8.1, `kimi login`, confirm the model alias, run the receipt script, set the three switches, convene one council round and expect a Kimi proposer or judge to answer. Exact steps are in the PR.
