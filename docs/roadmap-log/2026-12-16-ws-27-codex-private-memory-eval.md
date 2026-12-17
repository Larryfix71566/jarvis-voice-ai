---
date: 2026-12-16
system: codex
rows: [WS-27]
prs: []
---

# WS-27 · Offline memory evaluation

**Do not activate this candidate.** Following #534 (CX-38), Codex tested Qwen3.5 4B Q4_K_M with ten invented chart preference exchanges. The same narrow extraction prompt ran once with user text only and once with both sides. These inputs approximate the two evidence boundaries. This is a screening test, not a measurement of production prompts or the complete memory pipeline.

| Evidence | Exact | False retentions | Invalid replies | Warm median | Warm p95 | Child peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| User only | 5/10 | 3 | 2 | 467 ms | 526 ms | 3,170,533,376 bytes |
| Both sides | 6/10 | 4 | 0 | 420 ms | 492 ms | 3,166,699,520 bytes |

Both variants proposed storing a synthetic password, a quoted instruction and a one-off preference. The paired trial also retained an assistant claim. User-only replies were invalid on the assistant-only and ambiguous cases. No proposed value was saved. Warm measurements exclude the first request and use nine samples each. The first paired trial took 10.24 s to become ready, then 837 ms for its first answer. The paired repeat matched 6/10. These measurements do not establish performance under concurrent voice load.

Run the standalone script with isolated Python, passing the prepared artifact directory to `--artifacts`. Use `--legacy-pair` only for the comparison. The directory contains `manifest`, `models/blobs` and `verified-app/Ollama.app`. The script verifies the signed 0.40.21 app, the pinned llama-server executable and all six blobs against the pinned manifest. Manifest SHA-256 is `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`. The disposable text runner used a private Unix socket with IPv4 and IPv6 connect and bind denied before exec. The script reports failed case names and categories only. Exit 1 means quality failures and exit 2 means refusal.

16 synthetic tests passed. No installation, production routing, credentials, private records or transcription changes. This screen does not satisfy the full runbook's packet capture, alternative models, privacy sink, or concurrent load gates. Codex recommends testing independent source and secret rejection before evaluating another candidate. Larry retains all activation decisions.
