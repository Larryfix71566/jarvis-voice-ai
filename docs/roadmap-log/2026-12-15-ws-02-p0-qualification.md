---
date: 2026-12-15
system: codex
rows: [WS-02]
prs: [514]
---

# WS-02 · Remote development P0 evidence

**Hold SSH.** Larry requested [P0](../../ROADMAP.md#remote-development-priorities) after #513. Account-side prerequisites were owner-confirmed. The effective service identity, access mode, isolation and baseline on the Mac are unverified. No activation or acceptance credit.

## Executed offline

Compared [main f708846](https://github.com/Larryfix71566/jarvis-voice-ai/tree/f708846d9e0a5473bfec951811b6792720a96e67) and [next 9aae006](https://github.com/Larryfix71566/jarvis-voice-ai/tree/9aae0062506ce2a019c5f771873ccdc1fb1826f2). Verified the Git blob hashes of the selected source and configuration files. Used Python 3.12.16 on Linux x86_64, a temporary harness and a synthetic child executable. Two runs agreed. No actual CLI inference, credential use, SSH session or MCP server. These are focused probes. The full pytest suite was not run.

| Developer policy with saved preferences off | main | next |
| --- | --- | --- |
| Access mode unset | direct_api, Anthropic API guard allowed | subscription, API guard refused |
| subscription_only | subscription, API guard refused | subscription, API guard refused |
| direct_apis_disabled | direct_api selected, API guard refused | subscription, API guard refused |

The table separately tests `model_routing.resolve_policy("developer", include_preferences=False)` and `provider_access.require_api_access` for Anthropic. No client was constructed. A permitted guard alone cannot establish a charge. In subscription-only mode, both snapshots denied OpenAI and Anthropic API use, a direct fallback, and confidential or local-only text on the external Claude route. Public text passed that route check. The configured developer profile is `claude-opus` / `claude-opus-5`. At the policy check, main's text-only subscription lacked developer tools. Next declared text and tools. Actual tool capability, Desktop selection, service overrides and sign-in still require independent evidence.

In each snapshot the text adapter passed **5/5** synthetic cases per run. A local stub received a synthetic prompt on stdin, saw the requested model, restricted/no-tools arguments and its own temporary working directory and process group. Eight injected credential, endpoint, proxy and MCP markers stayed out of the child environment. Success, usage limit, malformed output, timeout and asynchronous cancellation each left the checked child and temporary directory gone. The stub checked arguments, not a real CLI's enforcement. No descendant tree, account, network-wide egress or workload certification is inferred.

## Inspected and remaining

Both native tool adapters list Claude Code 2.1.290 and 2.1.291. The [2.1.291 receipt](../acceptance/command-console/receipts/ws17-claude-291-native-contract-2026-10-21.json) covers an offline Haiku fixture with zero inference calls. It cannot certify the developer model, an SSH helper or the later interactive MCP beta. Keep the beta isolated from Mortimer's runtime.

1. Codex on the Mac records the Desktop and service-resolved CLI versions, executable hash, effective revision, model, access mode, overrides and sign-in class without copying secrets. Check the actual service separately from a terminal inventory. Stop if the billing route is uncertain. Reconfirm available headroom before a pilot.
2. Verify the trusted host and restricted identity, disposable checkout and separation from live data on both ends. Review synced and local plugins, skills, hooks, MCP arguments/environment, connectors and Git credentials before any connection. Keep paths, raw configuration, private content and service receipts local.
3. Record current-workflow completion time, usage, CPU/memory and voice responsiveness using approved synthetic inputs. No live voice changes. Return only a sanitized summary for the daily batch. Keep P1 on hold until P0 is evidenced and Larry authorizes the connection. WS-45 phases 2 and 3 remain parked.
