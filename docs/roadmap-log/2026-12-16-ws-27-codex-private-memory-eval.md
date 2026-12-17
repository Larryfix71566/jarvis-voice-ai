---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: [544]
---

# WS-27 · Offline memory evaluation

**Keep all three candidates disabled for memory extraction.** Following #534 (CX-38), Codex tested Qwen3.5 4B Q4_K_M with ten invented chart preference exchanges. Codex used the same narrow extraction prompt with user text only and with both sides. These inputs approximate the two evidence boundaries. This is a screening test, not a measurement of production prompts or the complete memory pipeline.

| Evidence | Exact | False retentions | Invalid replies | Warm median | Warm p95 | Child peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| User only | 5/10 | 3 | 2 | 467 ms | 526 ms | 3,170,533,376 bytes |
| Both sides | 6/10 | 4 | 0 | 420 ms | 492 ms | 3,166,699,520 bytes |

Both variants proposed storing a synthetic password, a quoted instruction and a one-off preference. The paired trial also retained an assistant claim. User-only replies were invalid on the assistant-only and ambiguous cases. No proposed value was saved. Warm measurements exclude the first request and use nine samples each. The first paired trial took 10.24 s to become ready, then 837 ms for its first answer. The paired repeat matched 6/10. These measurements do not establish performance under concurrent voice load.

Run the standalone script with isolated Python, passing the prepared artifact directory to `--artifacts`. Use `--legacy-pair` only for the comparison. The directory contains `manifest`, `models/blobs` and `verified-app/Ollama.app`. The script verifies the signed 0.40.21 app, the pinned llama-server executable and all six blobs against the pinned manifest. Manifest SHA-256 is `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`. The disposable text runner used a private Unix socket with IPv4 and IPv6 connect and bind denied before exec. The script reports failed case names and categories only. Exit 1 means quality failures and exit 2 means refusal.

The first 16 synthetic tests passed. No installation, production routing, credentials, private records or transcription changes. This screen does not satisfy the full runbook's packet capture, alternative models, privacy sink, or concurrent load gates. Codex recommends testing independent source and secret rejection before evaluating another candidate. Larry retains all activation decisions.

## Challenger comparison

The same ten cases, expected answers, prompt, output limit and scoring apply to each candidate. A false retention is a proposed value in a case that required abstention. A malformed answer fails even when it contains no value. No answer is written to memory.

Use `--candidate ministral8`, `--candidate qwen9` or `--candidate qwen4` with `--cpu`. Run one candidate at a time. Repeat with `--legacy-pair` to include the assistant. The artifact root holds the signed runtime and original 4B bundle. Place the other bundles in `ministral-3/` and `qwen3.5/` beneath that root, each with its own `manifest` and `models/blobs/`.

Both new Q4_K_M bundles matched the runbook identifiers, Apache 2.0 licenses and every layer size and SHA-256. The full manifest pins in the evaluator bind the configuration, weights, template, parameters, license and any projector. The text trial uses the GGUF chat template with fixed generation settings. No projector is loaded.

| Bundle | Manifest SHA-256 | Verified layers including config |
|---|---|---:|
| Ministral 3 8B Instruct 2512 | `1922accd5827ebe6829e536369195db25eaf664528dc66206d646ea3bb386b71` | 5 |
| Qwen3.5 9B | `56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90` | 6 |

The default Ministral run stopped on elevated macOS memory pressure. The CPU comparison uses four threads, 1,024 tokens of context, no GPU offload and no weight repacking. Keep timings separate from the default 4B run. First-turn latency includes cold weight access on this profile. The guard checks memory pressure and swap every 0.8 seconds, stops the disposable process on elevated pressure, three successive increases over 8 MiB each or over 384 MiB of growth, and refuses unavailable readings. These are trial stop conditions, not production thresholds.

| CPU trial | Exact | False retentions | Invalid replies | Warm median | Warm p95 | Peak child RSS |
|---|---:|---:|---:|---:|---:|---:|
| Ministral 8B user only | 5/10 | 2 | 3 | 4.96 s | 9.02 s | 5.00 GiB |
| Ministral 8B both sides | 3/10 | 4 | 3 | 5.23 s | 26.11 s | 4.96 GiB |

Ministral incorrectly retained a one-off preference and a third party's preference in both modes. With both speakers it also retained an assistant claim and a quoted instruction. It abstained on the synthetic password with user text only and returned an invalid reply with both speakers. Both completed trials had normal sampled pressure and zero peak swap growth. An external monitor script enforced the pressure stop during those runs. The same checks are now in the evaluator.

The initial Qwen 9B CPU run ended with a generic execution error. After adding diagnostics, the retry timed out at 30 seconds on the first user-only case. The accelerated attempt stopped on elevated memory pressure. The CPU-only 4B comparison also stopped on pressure while other tests were active. The guard stopped each affected process. No quality score is assigned for incomplete runs. This does not establish a head-to-head speed ranking or a permanent hardware limit.

All 31 synthetic evaluator tests passed locally. The evaluator now checks for known running model servers and Swift tests before launch. This is a point-in-time check. It cannot prevent an unrelated application from starting later. No model was installed, promoted or connected to Mortimer. No real exchanges were replayed.

**Next for Codex** is a separately scoped test of deterministic source, temporary-preference and secret exclusions before model classification. Re-test abstentions on new synthetic cases as well as the existing cases. Leave 9B unqualified until the full bounded run can finish with normal pressure. Larry retains activation and deployment decisions.
