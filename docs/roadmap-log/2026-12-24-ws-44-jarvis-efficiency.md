---
date: 2026-12-24
system: codex
rows: [WS-44]
prs: [583]
---
# WS-44: preserve Jarvis samples while reducing inference memory

System: Codex. Session: `01a2a617-85a5-7ba1-889d-b2b3d00c1dd3`.
Branch: `codex/ws44-jarvis-efficiency`, targeting `next`.
Implementation PR: [#583](https://github.com/Larryfix71566/jarvis-voice-ai/pull/583).
Assignment: merged claim [#582](https://github.com/Larryfix71566/jarvis-voice-ai/pull/582),
WS-44 / CX-46 on main `eb8dd175`. Implementation starts from next
`9fbf934a4aa7309a776c71e477bb19da4bf6f202`, using the CX-46 exception to
merging main. No §3 numbers reserved; no files outside the assigned scope.

## Cause and changes

The service loaded every installed designed model at startup, including in
Daniel-only sessions. Loading now starts through the existing `/warm` or cold
synthesis path; the bot already warms its selected designed voice on session
start and voice change. A warmed Jarvis model stays resident. This does **not**
unload Jarvis when switching back to Daniel. A cold Jarvis selection can use
the existing Daniel fallback until warming completes; the readiness API and
fallback behavior are preserved.

The pinned mlx-audio 0.6.9 Qwen generator repeats speaker-embedding extraction
for the same reference on each sentence. A one-entry cache returns that exact
embedding for the same loaded, unmodified reference object and sample rate.
A different reference replaces it. No generated speech cache, new reference,
quantization, weight conversion, or sampling change is used.

Qwen's normal generator tail resets the streaming decoder and clears MLX's
allocator, but closing a suspended generator bypasses those statements.
The service adapter now closes the underlying generator, synchronizes,
resets decoder state, and clears unused allocations in `finally`, including
cancellation and inference errors. It also caps MLX's unused reusable cache
at 128 MiB. This leaves live model tensors intact and trades some allocation
work for lower peak memory. The adapter is limited to the pinned Qwen class
and runs on the existing serial designed-voice worker.

The chosen reference, model, Full Isolation processing, pitch/tone defaults,
saved tuning, stream chunk size, seed behavior, and Daniel engine are unchanged.

## Local measurements

Apple M5, Mac17,4, 16 GiB RAM. Isolated checkout/environment; no playback or
production writes, restarts, activation, or release. Same local assets and
Python 3.12.13 environment for baseline and candidate; mlx-audio 0.6.9,
mlx/Metal 0.33.0, kokoro-onnx 0.6.1, sherpa-onnx 2.0.3, numpy 2.5.5.
The baseline service, tuning and effects sources were byte-verified against
next `9fbf934a`. The native helper was compiled from that checkout's unchanged
Swift source. Both engines include Kokoro resident for fallback.

Numbers below are decimal GB, **process-tree physical footprint**, sampled
every 10 ms, rather than RSS alone. RSS can shrink when macOS compresses or
pages memory out, hiding the old engine's cost. Raw reports also retain RSS,
CPU, MLX allocations, text/output hashes and asset digests. Sampling can miss
shorter peaks and tree totals can double-count shared pages. Background Mac
activity was not stopped. These are local observations, not confidence bounds.

Twenty-one unique synthetic sentences per engine, first request separated
from 20 warm requests:

| Warm metric | Baseline p50 / p95 | Candidate p50 / p95 |
|---|---:|---:|
| First engine PCM, ms | 413.6 / 428.6 | 403.5 / 415.4 |
| Wall time / audio duration (RTF, lower better) | 0.870 / 0.878 | 0.873 / 0.880 |
| Peak footprint, GB | 5.572 / 5.644 | 4.643 / 4.644 |
| Post-turn footprint, GB | 3.605 / 3.722 | 3.276 / 3.282 |
| Process-tree CPU seconds per request | 3.219 / 3.902 | 3.354 / 4.054 |

This is about **17% lower median peak memory** and **9% lower post-turn
memory**. The small first-PCM difference is not a material speed claim:
throughput is essentially unchanged and CPU time rose about 4% in this run.
Loaded MLX active allocations remain about 2.589 GB; the selected model is
still substantially larger than Daniel.

Fresh-process load-to-ready in this paired run was 2.204 / 2.468 seconds;
the first request after ready took 838 / 581 ms to first PCM. Combined,
load plus first PCM was about 3.04 seconds for both. OS/model caches were not
flushed. Earlier first-run import/kernel effects were much larger, so these
are not universal cold-start bounds.

Separate repeated-text runs (11 requests each) had warm first-PCM p50/p95
412/435 ms versus 407/418 ms, RTF p50 0.872 versus 0.876, and peak footprint
p50 5.538 versus 4.633 GB. This optimization caches conditioning only; novel
sentences and repeated sentences both execute the full generator.

Two concurrent synthetic CPU competitors, 11 requests each: first-PCM
p50/p95 445/465 ms versus 442/457 ms, RTF p50/p95 0.947/0.955 versus
0.961/0.975, peak footprint p50/p95 5.528/5.635 versus 4.509/4.658 GB.
This is a bounded contention check, **not actual simultaneous hearing/router
acceptance**. That integrated physical test remains outstanding.

Daniel, same five-line corpus and 11 requests: after old eager Jarvis loading,
warm post-turn footprint p50/p95 was 3.409/3.433 GB; with lazy loading it was
0.656/0.680 GB. First-PCM p50/p95 was 558/618 versus 563/633 ms, and RTF
p50 0.210 versus 0.212. All 11 Daniel output hashes matched. Jarvis's warm
first PCM arrives sooner than Daniel's phrase-sized output on this corpus,
but its full-sentence generation takes roughly four times as long and its
resident footprint remains roughly five times as large. **No parity claim.**

## Voice preservation, cancellation, and tests

- **54/54 completed paired Jarvis requests were byte-identical:** 21 unique,
  11 repeated, 11 five-line-cycle, and 11 under CPU contention. Their text
  hashes, PCM lengths and output hashes match. Engine-level preview seeding
  fixes sampling while exercising the same generator/effects as live speech;
  HTTP preview buffering and speaker playback latency are not measured.
- The interrupted-stream runs exposed roughly 3.24 GB of unused MLX cache
  retained by the old engine after cancellation. The adapter releases it
  while preserving the loaded model. The final 11-request pair had post-turn
  footprint p50/p95 6.533/6.533 GB versus 3.386/3.404 GB (about 48% lower).
  Drain after closing immediately at first PCM was 1.9/9.3 ms versus
  3.9/11.3 ms p50/p95, measured before benchmark bookkeeping. This is a
  boundary-aligned engine test, not arbitrary-time physical barge-in latency.
  Stopping remains at the model's next chunk boundary; GPU work is not made
  preemptible mid-chunk. All 11 interrupted output hashes also matched.
- Eleven alternating cancelled/completed candidate requests included five
  full sentences after cancellation; all five matched the corresponding
  baseline PCM. Tuning and preview/live priority regression tests pass.
- **201 focused cases passed:** 193 existing service/tuning/fallback cases
  plus eight new efficiency cases. The service-only environment initially skipped
  the bot-client integration because it lacked Pipecat; it was subsequently
  run successfully with installed bot dependencies read-only and bytecode
  writing disabled. No case is left skipped in the completed focused set.
- New tests cover reference identity/rate and bounded replacement, failed
  extraction, exact generation arguments/chunks, cleanup on exhaustion,
  cancellation and error, cleanup failure, reference changes after cancel,
  and lazy application startup followed by explicit warming.
- Ruff F, Python compilation, Swift helper compilation, `git diff --check`,
  and the implementation branch's roadmap checker passed (0 errors/warnings).

Focused test command (using an interpreter with bot dependencies for the
fallback integration; `--confcutdir` isolates this standalone service from
unrelated bot-wide fixtures):

```text
python -B -m pytest --confcutdir=tests/unit -q -rs --tb=short
  tests/unit/test_jarvis_efficiency.py
  tests/unit/test_mortimer_speech_designed.py
  tests/unit/test_mortimer_speech_service.py
  tests/unit/test_mortimer_speech_full_isolation.py
  tests/unit/test_mortimer_speech_tuning.py
  tests/unit/test_mortimer_speech_tuning_jarvis.py
```

## Evidence and next actor

Local raw reports and test logs: `/private/tmp/jarvis-efficiency-evidence/`.
Reproduce with `scripts/benchmark_jarvis_efficiency.py` as documented in the
service README, replacing `--service-dir` with the baseline snapshot or the
candidate. Use `--novel-text --runs 21`, `--repeat-text --runs 11`,
`--cpu-workers 2 --runs 11`, and `--cancel --runs 11` separately. For Daniel,
use `--voice bm_daniel`; `--startup-all` simulates the baseline's eventual
eager-load footprint. Alternate-cancel recovery uses both `--cancel` and
`--alternate-cancel`. Each engine/case uses a fresh process; paired engines
are run sequentially, not together.

The temporary benchmark manifest was reconstructed from the saved selected
reference/transcript and the existing Full Isolation defaults, with an
absolute local model snapshot. Its digest is in the local reports; it is not
claimed to be the live manifest. No audio, transcripts, embeddings, weights,
or live settings were committed or uploaded.

- Reference SHA-256: `3482592014ce8c941210eb6366718bb98a482045588c21cd721241acc200de16`.
- Qwen model SHA-256: `d7c7ed3e3464e3e59de0f955b3755891fa8319ff061c3f0307fe2e1343bc122d`.
- Speech tokenizer SHA-256: `836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258`.
- Denoiser SHA-256: `7b3afbb260a08fe9af3d16e3bda992971be1e7e951d1dee7c2d235f5c43f5631`.

Next actor: independent Claude/Kimi review, then Larry's merge decision.
Physical hearing/router concurrency, actual playback/interruption timing,
and Larry's final voice acceptance remain separate release acceptance work.
No listening-equivalence claim beyond the measured byte-identical fixtures,
no production installation, and no release run in this slice.
