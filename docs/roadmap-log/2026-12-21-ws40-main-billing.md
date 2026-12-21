---
date: 2026-12-21
system: codex
rows: [WS-40]
prs: [553]
---

# WS-40 subscription billing on main

Under #552 and CX-41, default the 14 workloads to subscription access. Block Anthropic, OpenAI, Moonshot/Kimi and DeepSeek paid inference in all modes, including legacy clients, gateway selections, failed subscription routes and diagnostics. Preserve explicit eligible third-party routes where policy allows. Keep the existing local speech, privacy and tool receipt requirements.

## Evidence

The base was GitHub main at 4e8d2ad. With synthetic inputs, no saved choices, subscription gates enabled and network access blocked, the resolver selected nine subscription workloads in each of four configurations (unset, legacy, direct_apis_disabled and subscription_only). Four stopped on source privacy and vision stopped on missing image support. Eligible Gemini and Grok controls still passed where permitted. These checks exercised policy and resolution with an isolated registry loader. They did not run a model, verify an installed CLI or inspect a bill.

## Handoff

Larry merges after validation. Main has no verified subscription voice adapter. An unavailable voice model, missing capability or missing gate stops the request without paid fallback. Installed Mac voice and tool acceptance remain open. No production settings, keys, service activation or deployment changed.
