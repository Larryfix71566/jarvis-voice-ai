---
date: 2026-12-24
system: codex
rows: [WS-44]
prs: [584]
---
# WS-44: exact embedding rows and overlapped Jarvis effects

System: Codex. Session: `01a2a617-85a5-7ba1-889d-b2b3d00c1dd3`.
Branch: `codex/ws44-jarvis-efficiency`, targeting `next`.
Implementation PR: [#584](https://github.com/Larryfix71566/jarvis-voice-ai/pull/584).
Assignment: merged claim #582, WS-44 / CX-46 on main `eb8dd175`.
This follows merged #583 and starts from next
`3c9f35d7e981efe58474924e92276b2b06d4933f`. CX-46 authorizes refreshing
from next without merging main. No shared numbers/configuration keys reserved;
no changed files outside the claimed scope. Production is untouched.

## Cause and implementation

The local Qwen model keeps a 151,936 x 2,048 BF16 text-embedding table in
Metal memory: 622.3 MB, although any sentence uses only a small number of rows.
The new inference-only `qwen_embedding.py` maps the original local
`model.safetensors` read-only and copies the requested rows. It validates the
table's shape, dtype and byte range against the loaded embedding. BF16 bits
are reinterpreted, not converted or quantized. Every vocabulary row remains
available. Lazy loading replaces that table before evaluating the remaining
weights; ready still means the other weights have finished loading.

Only the compatible local unquantized layout uses this path. Hub identifiers,
missing or incompatible tables, sharded layouts and quantized embeddings
retain the native implementation. The checkpoint must remain unchanged while
loaded; a changed file signature fails lookup and follows the existing
synthesis-error/fallback path. The open read-only mapping stays with the
model, and its clean file-backed pages are reclaimable by macOS. There are
no new model assets, downloads, generated-speech cache, training or exports.

Profiling also found that Full Isolation effects ran serially after each
model chunk: approximately 0.87 seconds of a 2.63-second sample request.
One effects worker now processes a chunk while the original model worker
prepares the next. The first audio chunk is processed before prefetch starts.
One pending effects task, one prefetched source chunk and a one-slot PCM
queue preserve the previous bounded source-pull behavior. There is no
parallel access to effects state. Pending work is joined before flush,
context cleanup, retry or another turn. Model errors still drain valid
preceding audio; cancellation discards pending output and does not flush.

The Qwen adapter checks the stop event between acoustic prediction steps so
prefetch can stop before the next PCM yield. The original talker is restored
in `finally`, and the existing decoder/MLX cleanup still runs. GPU operations
and denoiser calls already executing remain non-preemptible. All MLX work
and preview seeding stay on the original serial model worker. Daniel, tuning
controls/defaults, pitch/tone processing, the chosen reference and weights,
chunk duration and fallback behavior are unchanged.

## Measurements on Larry's Mac

Apple M5 / Mac17,4, 16 GiB RAM; Python 3.12.13, mlx-audio 0.6.9,
mlx/Metal 0.33.0, kokoro-onnx 0.6.1, sherpa-onnx 2.0.3, numpy 2.5.5.
Separate sequential fresh processes used the same local assets and
environment. Baseline source bytes match merged #583 (`3c9f35d7`); final
report source hashes match this implementation. The original Swift helper
was compiled in the isolated environment. No playback, service listener,
production write, restart, installation or release was performed.

Twenty-one unique synthetic sentences per implementation, separating the
first request from 20 warm requests. Memory is decimal GB of process-tree
physical footprint, sampled every 10 ms, including the resident Daniel
fallback. RSS alone hides much of the Metal/compressed-memory cost. Sampling
can miss short peaks and tree totals may double-count shared pages.
Background Mac activity was not controlled; these are observations, not
confidence bounds or acoustic latency measurements.

| Warm metric | Merged #583 p50 / p95 | This change p50 / p95 |
|---|---:|---:|
| First engine PCM, ms | 408.0 / 425.5 | 397.2 / 413.7 |
| Wall time / audio duration (RTF, lower better) | 0.855 / 0.862 | 0.617 / 0.637 |
| Post-turn footprint, GB | 3.277 / 3.283 | 2.651 / 2.660 |
| Peak footprint, GB | 4.494 / 4.643 | 3.872 / 3.907 |
| Process-tree CPU seconds per request | 3.218 / 3.888 | 3.185 / 3.713 |

Median RTF is **28% lower**, post-turn footprint **19% lower** (626 MB),
and peak footprint **14% lower** than the already-merged first slice.
Loaded post-turn MLX active allocations fall from 2.589 to 1.966 GB.
The small first-PCM and CPU differences are not separate improvement claims.
Fresh-process load-to-ready was 2.456 versus 2.927 seconds, and the first
request after ready took 709 versus 692 ms to first PCM: combined startup
was 3.16 versus 3.62 seconds in this pair. OS/model caches were not flushed;
there is no cold-start speedup claim.

Eleven requests with varied seeds and nondefault settings (expressiveness
0.7, top-k 30, top-p 0.8, repetition penalty 1.7, pitch +125 cents): warm
RTF p50/p95 0.849/0.878 versus 0.630/0.656. First PCM was 402/426 versus
410/467 ms, showing that the throughput improvement does not guarantee
lower first-audio latency for every setting/request.

With two concurrent synthetic CPU competitors, 11 requests: warm RTF
p50/p95 1.111/1.135 versus 0.693/0.725; first PCM 486/523 versus
456/467 ms; peak footprint 4.466/4.468 versus 3.845/3.847 GB.
The benchmark's tree CPU totals include its synthetic competitors, so those
CPU totals are not treated as speech-engine savings. This is not actual
simultaneous hearing/router acceptance.

Eleven first-PCM cancellations: warm drain p50/p95 4.8/9.1 versus 5.5/8.6 ms;
post-turn footprint 3.312/3.374 versus 2.698/2.776 GB. Eleven alternating
cancelled/completed requests include five completed sentences after a cancel;
their RTF p50/p95 is 0.863/0.873 versus 0.599/0.655. Cancellation is measured
before bookkeeping, at an engine chunk boundary, not during arbitrary-time
physical playback or barge-in. Deterministic tests separately exercise an
active effects task and acoustic-step cancellation during prefetch.

Daniel was also run on the same 21 unique text inputs, in a separate process
with designed voices left cold. Warm RTF p50/p95 was 0.310/0.326,
post-turn footprint 0.654/0.696 GB, and first PCM 1,209/1,331 ms. On this
corpus Jarvis emits streaming PCM earlier, but median full-request time is
2.52 seconds versus Daniel's 1.21 seconds. Jarvis still needs about twice
the generation time per audio second and four times the resident footprint.
The engines produce different durations/prosody, so this is a remaining-gap
comparison, not identical-work arithmetic or a parity claim.

Repeated-text measurements exposed a latency/CPU tradeoff and were checked
in a second pair with execution order reversed (final before baseline),
without any intervening source change. Each pair uses 11 requests:

| Repeated-text warm metric | Baseline then final | Final then baseline, reported baseline → final |
|---|---:|---:|
| First PCM p50 / p95, ms | 411/421 → 492/546 | 399/419 → 441/496 |
| RTF p50 / p95 | 0.871/0.918 → 0.737/0.778 | 0.851/0.863 → 0.654/0.688 |
| CPU seconds p50 / p95 | 2.484/2.644 → 4.002/4.193 | 2.311/2.495 → 3.019/3.565 |

The final post-turn footprint remained about 2.649 GB in both. Median
completion RTF improved 15–23%, but first PCM was 42–81 ms later and CPU
time was 30–61% higher. The cause of that workload-specific timing/CPU
difference is not established; reversing order did not eliminate it. This
is an explicit limitation, not attributed to background load without proof.
The change provides a substantial throughput/memory improvement, **not a
universal first-audio or CPU improvement**. These raw reports are
`baseline-repeat[-check].json` and `final-repeat[-check].json`.

## Regression evidence

**87/87 paired Jarvis requests have matching PCM hashes and lengths**:
70 complete outputs and 17 interrupted prefixes. The pairs cover 21 unique
texts, 11 varied-seed/tuning requests, 11 under CPU contention, 11
cancellations, 11 alternating cancellation/recovery requests, and two sets
of 11 repeats.
Text hashes, seeds and asset digests also match. Eleven earlier paired
Daniel requests on the unchanged Daniel path match as well. Deterministic
engine-level preview seeding exercises the live generator/effects without
HTTP preview buffering; this proves exact output for the tested fixtures,
not universal perceptual equivalence or physical playback behavior.

**220 focused tests passed, none skipped**, using installed bot dependencies
read-only with bytecode writing disabled. The two warnings are existing
dependency deprecations. This comprises the 193 existing speech service,
Full Isolation, tuning and bot-fallback cases plus 27 efficiency cases.
New coverage includes exact F32/F16/BF16 row values, owned output lifetime,
malformed/mismatched layouts, checkpoint mutation detection, unsupported
layout fallback, deterministic model/effects overlap and ordering, first-PCM
priority, error draining, cancellation with active effects, no flush after
cancel, and talker restoration/cleanup. Existing backpressure, saved-tuning
retry, preview/live priority and Daniel fallback regressions also pass.

```text
python -B -m pytest --confcutdir=tests/unit -q -rs --tb=short
  tests/unit/test_jarvis_efficiency.py
  tests/unit/test_mortimer_speech_designed.py
  tests/unit/test_mortimer_speech_service.py
  tests/unit/test_mortimer_speech_full_isolation.py
  tests/unit/test_mortimer_speech_tuning.py
  tests/unit/test_mortimer_speech_tuning_jarvis.py
```

Ruff F, Python compilation, `git diff --check`, and the implementation
branch's roadmap checker pass (0 errors/warnings).

## Reproduction and next actor

Local raw metrics and test logs: `/private/tmp/jarvis-efficiency-followup/`.
Use `baseline-*.json` and `final-*.json`; earlier `candidate-*` and smoke
reports are exploratory and do not describe the final first-PCM scheduling.
The benchmark records source/package/asset digests, text and PCM hashes,
CPU, physical footprint, RSS and MLX memory without storing audio/transcripts.
Run the README command with `--novel-text --runs 21`, `--repeat-text --runs 11`,
`--cpu-workers 2 --runs 11`, `--cancel --runs 11`, and
`--cancel --alternate-cancel --runs 11` separately. The tuning pair adds
`--novel-text --vary-seed --runs 11 --tune` with the settings above. Each
case is a fresh process; baseline and final run sequentially, not together.

The temporary manifest reconstructs the saved selected reference/transcript
and existing Full Isolation defaults with an absolute local model snapshot;
it is not claimed identical to the live manifest or Larry's live tuning.
No assets, audio, reference transcript, embeddings or live settings are
committed or uploaded. Reference, manifest and model digests match across
the paired runs. The unchanged reference SHA-256 is
`3482592014ce8c941210eb6366718bb98a482045588c21cd721241acc200de16`;
model SHA-256 is
`d7c7ed3e3464e3e59de0f955b3755891fa8319ff061c3f0307fe2e1343bc122d`.
Tokenizer/denoiser hashes remain those recorded in the first-slice log.

Next actor: Larry's merge decision; cross-system review is optional under
current ROADMAP rules 14/15. Physical hearing/router concurrency, playback
and interruption timing, and Larry's final live voice acceptance remain
separate release work. This slice does not install or activate anything.
