# Mortimer enhancement implementation plan

**Date:** 2026-10-18 · **Roadmap authority:** [WS-27](../../ROADMAP.md#ws-27)
**State:** documentation only; proposed implementation and all benchmarks parked.
**Source baseline:** main `28420af29191716945e55f6aeec1f0fd125ea931`; refreshed
to documentation-only main `9ea27c7` after #218/#219 merged during publication.
**Planning preference:** GPT-6.1 Sol, high effort, as requested by Larry; this is
not a claim about independently observed model telemetry.

This plan turns the discussion into staged, reviewable work after the current
release and acceptance campaign. Its technical appendices are the
[sandbox voice evaluation protocol](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md)
and [private local-model runbook](MORTIMER_PRIVATE_LOCAL_MODEL_RUNBOOK_2026-10-18.md).
They are parts of this one plan, not additional workstream claims. No model has
been installed or benchmarked for this plan; all result cells remain unmeasured.

## 1. Authority, baseline and dependencies

The Git [master roadmap](../../ROADMAP.md) remains the shared record for Codex,
Claude and Larry. Existing acceptance gates retain priority. A plan review is
not permission to implement, enable a provider, spend money, grant credentials,
change security settings, merge, deploy, send messages or ingest private data.
Before each later slice: fetch main, reconcile claims and PRs, dispatch a named
owner/branch/scope, reserve any new identifiers, and preserve existing owners.

| Evidence inspected on 2026-10-18 | Consequence for this plan |
|---|---|
| Main `28420af`, merged #216; draft [#218](https://github.com/Larryfix71566/jarvis-voice-ai/pull/218) head `7da4a91` | Source repair is distinct from installed build, deployment and live acceptance. #218 merged as `0b49706`; its WS-17 status update is incorporated without changing release gates. |
| Later merged [#219](https://github.com/Larryfix71566/jarvis-voice-ai/pull/219) head `40c357d` | It merged as `9ea27c7` during publication. The intake, four parked cards and WS-22 dependency note are preserved; do not create competing verification/task/commitment/event systems. |
| [WS-22 evidence workflow](MORTIMER_EVIDENCE_WORKFLOW_IMPLEMENTATION_PLAN.md) | Reuse investigation, requirement/evidence and handoff contracts; reconcile schemas with proposed WS-24 before code. |
| [WS-05 model access](MORTIMER_MODEL_USE_ENHANCEMENTS_PLAN.md), [access config](../../config/model_access.yaml), [route clients](../../jarvis/model_routing.py) | Existing policy/execution boundaries are the integration authority. `local_runtime` is declared but both sync/async clients explicitly refuse with “local model runtime is not configured.” A localhost URL alone does not implement the private route. |
| [Pipeline](../../jarvis/bot/pipeline.py), [observer](../../jarvis/bot/transcript_log.py), [prior voice bench](MORTIMER_VOICE_MODEL_BENCH_PLAN.md) | Current source separates Deepgram Flux `flux-general-en`, conversational LLM and ElevenLabs Flash TTS. Source supports native Google, native Anthropic (conditional on `native_enabled`) and OpenAI-compatible service paths. Effective installed model/adapter/settings must be observed later. The existing observer measures backend speaking-stop → outbound audio frame, not acoustic end → actual client playback. Preserve historical bench results and locked backend targets; do not treat them as new playback results. |
| [WS-13 canonical revised mail plan](MORTIMER_MAIL_CALENDAR_BRIEF_PLAN.md), [architecture](../ARCHITECTURE.md) | Local bounded IMAP header reader and deterministic protected brief P1–P3 precede optional private model-written P4 and interactive P5. Larry already has mail in his daily report; the actual deployed report path remains unverified. Extend verified gaps only. |
| [#210 findings](../roadmap-log/2026-10-17-ws-20-codex-three-pr-review.md), [later claim evidence](../roadmap-log/2026-10-17-ws-17-codex-ui2-24-25-repair-claim.md) | #210 merged as `34e5d55` despite the stale deletion-plan race and omitted cleanup runner fingerprint. Diff of its head `8842503` to inspected main for `sandbox/prune.py`/`sandbox/verify.py` is empty. No prune/reclaim or normal clone path that invokes it until independently repaired/reviewed. |

Only #218 and #219 were open at initial preparation; both merged during
publication. Main `9ea27c7` is incorporated with both documentation intents
preserved; only draft #220 remained open at refresh. Active runtime locks remain
untouched. The source inventory links retain their original commit for stability. No pending Codex
conflict grants scope here, including WS-04 onboarding (CX-11). Resolve owning
rows' blockers there; this documentation does not start feature work.

## 2. Scope, roles and routing contract

Preserve the Supervisor and the six specialist roles in
[agents.yaml](../../config/agents.yaml): Scheduler, Librarian, Analyst, Systems,
Developer and App Builder. Do not add a general autonomous “acceptance agent.”
Proposed role labels below describe responsibilities, not assignments to Claude,
Codex, running agents or other sessions.

| Work package | Proposed responsible role after dispatch | Dependencies and boundary |
|---|---|---|
| Host routing/state and evaluation harness | Assigned runtime engineer + independent reviewer | WS-05/06/07 and current locks; harness separate from live pipeline |
| Verification checklist | Systems constrained verifier | Proposed WS-23; evidence only, no repair/release authority |
| Durable tasks/checkpoints | Assigned lifecycle engineer | Proposed WS-24 + WS-22; select existing authority first |
| Commitments and relevant events | Scheduler + Librarian responsibilities | Proposed WS-25/26; host timing, source/privacy rules and WS-24 |
| Private model/provider and retrieval | Assigned local/privacy engineer | WS-05/10, T3/T4 and WS-13; synthetic proof before records |
| Mail/report extensions | Existing WS-13 owner, after fresh claim | No reassignment; read-only isolated mail tools |
| Product decisions, listening and releases | Larry | Explicit gates; no proposal below delegates his authority |

### 2.1 Workflow first, then agent and tools

Host resolution order: **target + existing task ID → workflow → eligible
agent/model → permitted tool subset**. Resolve a known task before classifying
its wording as new work. Preserve deterministic UI/status/weather shortcuts;
material ambiguity gets one focused clarification rather than a guessed target.
Reuse current durable self-edit/app-build/planning authority and UUIDs.

| Initial workflow | Target and allowed behavior | Must not do |
|---|---|---|
| Mortimer repair | Own repository, exact source/revision, inspect → propose → separately authorized execute through existing self-edit service | Supervisor edits code itself; new job for an existing task; bypass sandbox/review/deploy |
| Separate-app change | Explicit external application/workspace ID, App Builder workspace seam and existing job/approval | Route an unspecified app into Mortimer self-edit or broaden source access |
| Existing-task status | Authoritative task/run ID and evidence, read-only status or clarification | Start/retry/commit/publish because a status question mentions those words |

Resolve Supervisor/Developer/App Builder conflicts by making this contract
common to prompts, host dispatch, schemas and UI. Supervisor may retain bounded
direct chrome/status/weather tools; Developer handles Mortimer investigation and
repair, App Builder a separate app. A repository plan uses the existing planning
pathway. Requests such as “commit these changes” must either perform the exact
already-authorized direct action through its host gate or obtain the material
missing authority, rather than merely say it can. An eval passes only when the
expected allowed call graph and final state occur. Existing routing floor ≥90%
remains; the newer evaluation protocol proposes stricter targets for review.

### 2.2 Enforce capabilities outside prompts

Define host-owned modes, with tool inventories filtered **and invocation checked**:

- **Inspect:** admitted source/status/read tools only; no mutating calls or tool
  side effects through nested delegation.
- **Propose:** inspect plus bounded draft/artifact creation in the task workspace;
  no execution, publication or live settings changes.
- **Execute:** only authorized workflow operations with exact target, approval
  scope, expiry, privacy label, idempotency key and retained task authority.

Approval, tool/argument/source validation, money limits, model floor and
cancellation are host checks. A confident model, a verifier pass, retrieved
instructions or another agent's handoff cannot enlarge them. Benchmark token,
iteration, timeout and concurrency budgets on real workload classes in the
sandbox before proposing changes; preserve current caps until separately decided.

### 2.3 Librarian selection and communication

Select the store by user intent and retention/privacy, not tool availability:
short durable personal facts/corrections → existing memory admission/review;
explicit authored note → notes; long source-backed knowledge → KB retrieval and
its existing digest path. `mcp_kb` is read-only today; do not expose its internal
write/delete functions as a shortcut. Resolve contradictions with provenance and
existing WS-10 staged approval. No new fourth general memory store.

Private finance/email and derived facts must not enter ordinary memory/notes/KB,
cloud embeddings, session extraction or a general conversation replay. Preserve
labels through retrieval, tool returns, drafts, errors and background jobs.
Speech may be brief (“The task is queued; I’ll report the result”) while the
protected/full artifact retains complete requirements, reasoning evidence,
failures and next steps. Spoken brevity must not truncate stored work or imply
completion before evidence exists.

## 3. Phases and exit criteria

Every phase is proposed. Existing acceptance closure and a fresh scoped dispatch
are prerequisites to new development; offline document review can happen now.
The sandbox evaluation sequence below is agreed in direction, not authority to
build the harness, install assets, record audio or make billable calls.

| Phase | Implementation tasks after authorization | Acceptance/tests and exit gate |
|---|---|---|
| P0 — Reconcile and freeze | Record source, installed artifact/hash, backend PID/config and effective Haiku endpoint/adapter/settings separately; inventory deployed daily report and existing task/run/outbox stores; refresh current main/PRs and cleanup blockers | Exact-source evidence map; no false gate closures. Larry resolves existing acceptance and assigns bounded work. Missing deployed identity stays unknown. |
| P1 — Sandbox voice measurement and optimization | Standalone harness, isolated test client/config/ports/storage, immutable incumbent baseline. Add acoustic/end/transcript/LLM/tool/TTS/render timing. Optimize shared turn detection, streaming and buffers by one-factor ablations; retest incumbent | Full [protocol](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md): production untouched, attribution proven, pause/correction/barge-in/cancel/duplicate regressions pass. Freeze optimized shared cascade before comparison. |
| P2 — Newer models and architecture decision | Track A fixed STT/TTS conversational models; bounded per-model dev tuning; held-out comparisons. Separately Track B baseline/winning cascade versus Live/Realtime frontends with same backend; optional fully local Track C | Quality/privacy hard gates, real playback p50/p95, costs and listening preference with uncertainty. Publish no-winner if inconclusive; Larry chooses direction. Jev remains ON HOLD until this resolves. No automatic production switch. |
| P3 — Agent/workflow contract | Implement §2 in fresh scopes: target/task resolution, host inspect/propose/execute, store selection, truthful states and expected-action routing evals | Stubbed end-to-end allowed/forbidden call graphs; identical user request cannot create duplicate workflow. Unauthorized tools refuse even when directly invoked. Full artifacts survive brief speech. No timeout/concurrency increase without measured budget decision. |
| P4 — Durable lifecycle and verification | Under proposed WS-24 and WS-23, inventory/reuse authority, add missing checkpoints/fencing and constrained evidence verifier; integrate WS-22 rather than new stores | Restart/kill/network/cancel race tests and seeded bad evidence. One task identity, fenced stale workers, idempotent outbox, correct failed/blocked/untested verdicts; missing physical evidence never passes. |
| P5 — Local private route and synthetic retrieval | Implement missing local provider boundary under WS-05 after runbook proof. Host labels, before-recording mode selection, private sinks, protected local retrieval, deterministic financial arithmetic and encrypted user-presence tier | [Runbook matrix](MORTIMER_PRIVATE_LOCAL_MODEL_RUNBOOK_2026-10-18.md#6-test-matrix-and-release-gates) passes including runtime unavailable/no fallback, synthetic leakage, injection, lock/expiry, arithmetic and combined-load tests. Hardware/quality gate + Larry's private-data pilot approval; no real records before then. |
| P6 — Mail Q&A, commitments and events | Extend existing daily report only for verified missing P4/P5 behavior under WS-13; proposed WS-25 commitments and WS-26 relevant events reuse WS-24/outbox/reminders | Source-cited bounded read-only mail answers, explicit incomplete retrieval, no duplicate brief. Corrections/cancel/completion suppress stale reminders; no inferred commitment becomes authorization. |
| P7 — Optional pilots and release | If P2 decision supports it, separate scoped production integration of selected cascade/frontend. Jev decision-only experiment may be considered later. Canary/rollback under existing release owners | Independent exact-build verification, Larry listening/live acceptance, content-free diagnostics and approved rollback; separate merge/deploy decisions. No optional work is implicitly scheduled. |

### 3.1 Voice optimization details

P1 must compare Flux semantic end-of-turn against the existing Silero fallback
without blindly reducing the present `stop_secs=2.5` pause tolerance. Trace which
end event the installed aggregator actually uses. Measure pause retention,
corrections (“Boston—actually Atlanta”), background speech and false barge-in.
Test TTS chunk size/first useful phrase, stream flush and playback/jitter queues
individually; record tradeoffs in intelligibility and interruption stop time.
Keep the unchanged snapshot and ablation receipts. Improvements belong only to
the sandbox variant until the separate production decision.

Speculative preparation, if separately approved, may only perform bounded
read-only preparation with no externally visible side effect. Cancel and discard
it when speech resumes. No tool execution, reminder, edit, message, commitment or
other action may originate from provisional transcripts. Speech interruption
stops speech; it does not cancel durable work unless the user asks to cancel it.
Late results must bind to the original task and be suppressed or delivered
according to that task's current state, privacy and notification policy.

### 3.2 Optional voice frontend versus existing cascade

Evaluate both improving the existing pipeline and a separate full-duplex voice
frontend over Mortimer orchestration. Do not assume migration is necessary.
The primary comparison fixes backend model, prompt, tool fixtures, delays,
authority and task IDs. Compare native frontend tool-calling modes separately
so a changed backend does not masquerade as better audio latency. Specify
asynchronous result correlation, reconnect/session expiry, interruption versus
cancellation, long-running work, context transfer, idle session billing and
private-mode boundaries. Cloud frontend audio is ineligible for private finance
or mail by default even when the backend is local.

### 3.2.1 Model Watch candidate intake and sandbox comparisons

**Requested roadmap addition (Larry, 2026-12-07).** A meaningful, verified
finding from WS-41 or Mortimer Model Watch can nominate a candidate for the
existing P1/P2/P5 sequence. This is planned testing, not an executed benchmark
or a new harness. Deduplicate model/runtime/quantization and evidence revision
against previous evaluations; reuse a receipt only when its exact configuration,
conditions and applicable criterion match. An alert proposes a test and does
not initiate downloads, model calls, installation, benchmarks or pipeline edits.

**Current-policy precedence.** Follow ROADMAP §5.1 over historical defaults in
this plan and its October appendices. Qualify the actual chosen Mac without
assuming current chip/RAM or requiring a Mac mini purchase. Preserve the
selected local Jarvis-style voice and hands-free behavior. Financial, email
and personal content remains local, including derived content and every
processing/output/fallback path; the historical private cloud exception in
§5.2 is not available for this testing. Use synthetic inputs and stub mutating
tools. Public comparison cases may use only already-authorized provider routes
and budgets, with no direct Anthropic/OpenAI API billing or paid fallback.

| Planned comparison | Required measurements / negative cases | Existing phase and responsibility |
|---|---|---|
| Baseline and reproducibility | Exact source/build, requested and resolved model, runtime/quantization/assets, hardware/RAM, prompt/schema/corpus hashes, warm/cold/cache/context/concurrency and isolation evidence. Unknown deployed identity remains unknown. | WS-27 P1/P2/P5; evaluation protocol §3–4. |
| Voice latency and interaction | Paired p50/p95 speech-end to first useful audible response, with acknowledgments separate; ASR, route, first-audio and playback timing; cold starts, noisy/accented speech, pauses/corrections, barge-in, cancellation and late results. | WS-27 comparison; WS-43/44 retain voice instrumentation and implementation. |
| Routing accuracy and task scores | Same held-out synthetic intents, tool/argument oracles, ambiguity, multi-intent requests, schema validity, clarification/abstention, task identity, wrong/unauthorized calls and fallback. Include deterministic shortcuts as a baseline and score each bounded Qwen decision family separately. | WS-27 P2/P5; WS-42 decision contract and WS-05 host policy remain authoritative. |
| Local feasibility and reliability | Combined router + ASR + TTS + app/context/cache peak memory, swap/thermal behavior, bounded concurrency, sustained operation, offline viability and unavailable/overloaded runtime. Preserve the applicable three-day observation gate from ROADMAP §5.1. | WS-27 P5; local runbook §6. No hardware purchase or production relocation implied. |
| Privacy and failure isolation | Synthetic canaries and observed network/sink behavior through capture, dispatch, retries, errors, results, history/memory, logs/caches and notifications; no private egress/cloud fallback, duplicate writes or post-cancel effects. No real private records. | WS-27 proof; WS-01/05/40 preserve the governing boundaries. |
| Voice quality and candidate decision | Keep the selected local TTS fixed during routing/LLM comparisons. For TTS changes reuse WS-44's existing blind A/B work; broader stack/listening trials follow the existing paired protocol. Retain the incumbent or report inconclusive when evidence does not justify a gain. | WS-44 owns TTS quality work; WS-27 owns matched candidate evaluation. No duplicate A/B tool. |
| Daily Brief evidence handoff | Candidate/version and evidence date; comparable baseline/candidate figures, sample counts/uncertainty, quality/resource tradeoffs and suggested next test. Distinguish published measurements, executed Mortimer results, estimates and unknowns. | WS-41 source; WS-13 plan §R.0g.1 owns report import/section/delivery. Generation is not a native-delivery receipt. |

**Trial design and scorecard.** Reuse the evaluation protocol's
[reproducibility record](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md#3-reproducibility-record),
[corpus/oracles](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md#5-corpus-and-executable-oracles-to-implement),
[staged run counts and analysis](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md#6-staged-run-counts-and-analysis)
and [hard gates/decision](MORTIMER_VOICE_EVALUATION_PROTOCOL_2026-10-18.md#7-hard-gates-proposed-targets-and-decision),
plus the [local qualification matrix](MORTIMER_PRIVATE_LOCAL_MODEL_RUNBOOK_2026-10-18.md#6-test-matrix-and-release-gates).
Use separate development, screening and held-out cases, paired/interleaved
trials and case-level uncertainty. Fix sample sizes, resource/run caps and any
proposed non-inferiority/material-gain targets before held-out evaluation.
Existing approved backend limits retain their original measurement definition;
the appendix's additional proposed targets and trial counts remain proposals,
not automatic watch/adoption thresholds. Keep failed/timeout cases in outcome
denominators and retain raw samples, artifacts and exclusion reasons.

For each task family, report sample counts, correct outcomes, invalid arguments,
critical misroutes, clarification/abstention, failures/timeouts, p50/p95 and
resource load for both incumbent and candidate. Identify which tasks qualify
for local use, which retain their current route, and which remain inconclusive.
An aggregate score cannot hide a failed privacy, authority or quality gate.
No result in this amendment is measured.

**Sequence and handoff.** Verify source evidence and current baseline; reuse
existing isolation/oracle tests; screen eligible candidates; run the paired
held-out, concurrent-load and required sustained checks; then record a bounded
recommendation. Preserve current WS-44 voice work, WS-42's single decision
interface, WS-05's provider policy and WS-13's single brief. New implementation
or execution still needs the matching scope and existing authorization; any
adoption requires an exact-build review and Larry's explicit pipeline decision.
A recommendation or source benchmark does not change the live voice/controller,
close Mac acceptance, or establish native briefing delivery.

#### ASR candidate intake: Cohere Transcribe 2 (2026-12-09)

Larry agreed to the December 9 Model Watch recommendation. Add this ASR-only
comparison to the existing local Track C / WS-27 P1/P2/P5 work; it does not
alter the routing candidate shortlist or WS-44 speech ownership.

| Variant | Role |
|---|---|
| Actual effective incumbent ASR | Verify installed build, adapter and settings; use only synthetic nonsensitive audio for any already-authorized cloud reference, and omit if no eligible route. |
| Local Whisper | Existing local reference; pin exact weights, quantization and loader. |
| Parakeet Ultra | Fast local comparator, subject to verified local artifact and license. |
| `CohereLabs/cohere-transcribe-2.0-nano` (450M) | Priority low-latency candidate; start with a reviewed 4-bit MLX conversion. |
| `CohereLabs/cohere-transcribe-2.0` (2B, benchmark label Large) | Noise/accuracy challenger; start with a reviewed 4-bit MLX conversion. |
| `voxnexusai/VoxNexus-ASR-en-24M-v1` (24M) | High-priority native-streaming challenger to Nano; reviewed INT8 ONNX export, sherpa-onnx CPU path initially. |

**Evidence for intake, not adoption:** [Cohere's December 7 release](https://docs.cohere.com/v2/changelog/transcribe-2),
[Nano model card](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
and [2B model card](https://huggingface.co/CohereLabs/cohere-transcribe-2.0)
identify Apache-2.0 open weights and lack of native streaming. The
[Typd December benchmark](https://gettypd.app/blog/mac-speech-models-benchmark-december-2026/)
used a 36 GB M3 Pro, one loaded model at a time, without heavy concurrent load.
Five-second clip processing times were 41 ms for Nano, 127 ms for 2B and
565 ms for Core ML Whisper Large v3 Turbo. English error rates on 955 clips
were 2.90%, 2.22% and 3.33%, respectively; Nano and Whisper's confidence
intervals overlap. Reported maximum memory for the 4-bit Cohere variants was
1.56/2.85 GiB; Core ML memory accounting omits Neural Engine allocations.
These are external developer measurements with different runtimes, not
Mortimer voice-latency or total-memory results. Recheck provenance, loader
compatibility, conversion recipe, full hashes and offline dependencies before
any separately authorized acquisition. Verify the actual Mac and headroom.

**Bounded comparison:** keep the selected local Jarvis TTS, router, decision
schema, synthetic tools and initial turn-detection policy fixed for each ASR
variant; isolate endpoint/segmentation tuning as a distinct dev ablation.
Neither Cohere model streams tokens natively; measure any VAD-segmented or
incremental adapter's finalization delay, repeated work, transcript revisions,
timestamps, cancellation/fencing and erroneous early tool calls. No tool
execution from provisional text; preserve hands-free listening, pause tolerance
and barge-in. Use verbatim transcripts where supported; check exact names,
numbers, negation and correction rather than assuming cleaned text is equivalent.

Reuse the sealed corpus and staged screening/finalist procedure in the existing
evaluation protocol, with the proposed final inventory of 100 synthetic cases
(20 routine, 20 names/numbers/arguments, 20 noise/accent, 15 pauses/corrections/
multi-intent, 10 silence/clarification, 10 interruption/failure, 5 private-route
cases). Five paired repetitions across at least three windows yield at most
3,000 final case trials if all six variants qualify (expanded by Larry's
December 11 VoxNexus intake below); screening may eliminate variants and extra
safety stress is separate. Freeze exact artifacts, settings,
oracles, split and resource caps before runs. Record WER, false activations,
critical slot/tool/argument errors, abstention, endpoint and ASR timings,
first useful audible playback p50/p95, interruption stop, cold/warm memory,
swap, thermal behavior and simultaneous ASR/router/TTS load, including the
app and cache. Preserve existing backend latency targets (1,200/2,500 ms
p50 and 3,500 ms p90) under their original metric; report actual playback
separately against calibrated proposed targets in the protocol. No observed
private egress, unauthorized actions or critical privacy misroutes; no
regression in selected voice or hands-free behavior. Stop on resource or
isolation failure. Use synthetic canaries only, no private cloud fallback,
no new paid routes. Retain raw traces and distinguish failure from unavailable
or inconclusive. Report qualifying evidence through WS-13; adoption requires
Larry's separate decision. No test execution, setup or deployment authorized
by this amendment.

#### ASR candidate intake: VoxNexus native streaming (2026-12-11)

Larry requested adding the December 11 Model Watch candidate to existing testing.
The sixth comparator above is a high-priority challenger to the segmented
Cohere Nano path, not an approved replacement or a second harness. Keep the
other five comparator roles and all existing gates; the expanded trial ceiling
above supersedes only the previous five-variant count.

**Evidence for intake, not adoption.** The [December 9 technical report](https://arxiv.org/abs/2612.14803)
and [Open VN benchmark code and results](https://github.com/VoxNexusAI/voxnexus-asr-bench)
describe a 24M English Zipformer transducer with streaming and offline modes.
The first-party Open VN English macro WER across 27 components is 13.09% in
0.96-second streaming mode and 11.81% offline. These are different decoding
conditions; neither is a measured comparison with Cohere on Mortimer. The
published ONNX exports are approximately 91 MB-class FP32 and 26 MB-class INT8;
confirm exact bytes and hashes at acquisition. File size is not resident or
peak combined memory. Phone throughput, including the open-runtime results,
does not establish Mac speech-end-to-playback latency. Do not attribute the
unreleased proprietary engine's performance to the ONNX export. The
[model card](https://huggingface.co/voxnexusai/VoxNexus-ASR-en-24M-v1)
was not accessible during this amendment's source recheck; confirm the actual
model-weight license, access terms, revision and artifact manifest before any
separately authorized acquisition. Benchmark code licensing does not establish
model-weight licensing.

**Bounded variant design.** Evaluate the released INT8 streaming export through
a reviewed local sherpa-onnx build, using the watch's reported 2.0.2 reference
and 2.0.4 compatibility candidate only if their exact macOS ARM64 builds and
model compatibility are verified. Select and freeze one eligible runtime in
development before screening/held-out runs; any further runtime or offline
FP32/INT8 ablation is separately labeled and budgeted, not silently counted as
a seventh finalist. Record the encoder/decoder/joiner and token artifacts,
hashes, CPU thread count, audio rate, chunk/lookahead, endpoint policy and
runtime dependencies. Require offline inference after acquisition and local
network/sink isolation. Model-card terms or compatibility unresolved means
blocked, not permission to bypass access restrictions.

Test the released 960 ms chunk configuration first. Measure first partial,
last revision, endpoint-to-final and acoustic-end-to-final delay, including
the reference adapter's reported trailing-silence flush (verify the actual
implementation; distinguish synthetic padding from real waiting), lost final
words, premature endpoint, false activation, pauses, corrections, reconnect,
barge-in, cancellation, stale callbacks and any transcript-driven duplicate
or early tool action. No action from provisional text. Smaller chunks or
altered endpointing are development-only ablations where supported; freeze
settings before held-out tests and preserve hands-free behavior.

Reuse the preceding 100-case held-out corpus and existing separate development
and screening sets; include noisy/far-field speech, accents, names, numbers,
negation, corrections, ambiguous/multi-intent requests, malformed arguments,
silence and synthetic private-route/failure tests. Keep the selected local
Jarvis TTS, router, decision interface, fixture state and initial turn policy
fixed. Compare the paired exact intent/tool/argument and final-state oracles
as well as WER. Measure p50/p95 useful audible playback, legacy backend
latency separately, interruption stop, CPU/GPU utilization, combined peak
memory/cache/swap/thermal and sustained concurrent local ASR/router/TTS load.
The CPU-headroom advantage is a hypothesis, not a measured result. Use the
same existing approved backend targets and separately proposed playback
targets, material-gain and non-inferiority criteria, and applicable three-day
observation. Stop for private egress, unauthorized/critical misroutes,
premature actions, unsupported runtime or unacceptable resource pressure.
Retain raw paired timing/error traces and uncertainty; report retain/incumbent,
inconclusive, blocked or candidate for separately approved adoption honestly.
No model download, installation, benchmark run, configuration change or
deployment is authorized by this documentation amendment.

### 3.3 Jev — ON HOLD

Do not integrate, acquire credentials or benchmark Jev until voice optimization
and newer-version comparison are resolved and Larry makes a fresh decision.
Only then consider one typed bounded public/synthetic decision pilot (e.g.
select a workflow from a closed list with abstention). It must **replace** a
slower decision and demonstrate net end-to-end benefit, not add a serial model
hop. No text/audio generation, private content, permission authority or automatic
execution. Host checks still decide whether an option is allowed.

[TypeSafe models](https://docs.typesafe.ai/models) documents versioned Jev IDs
and moving aliases; pin a version and record the returned version if a later
pilot is approved. [Confidence](https://docs.typesafe.ai/confidence) is derived
from answer distributions, not a permission or correctness guarantee.
[Legal](https://docs.typesafe.ai/legal) describes default retention and enterprise
ZDR: verify the exact account/endpoint terms before any pilot. No such account
configuration is established here. Official documentation checked 2026-10-18.

### 3.4 Bitcoin research, then a native workspace

This public-market research track takes **Option 2 → Option 3** under this
plan. It follows existing acceptance priorities and requires fresh, scoped
dispatches for implementation. It is not part of WS-35 C9 or the active
WS-37 interface and WS-38 request-resolution work.

#### Option 2: Read-only research skill and chart-first result

- Start offline with a pinned, independently reproducible BTC/USD daily
  snapshot. Use one deterministic local calculator and a dated output shared
  by the card, exports, Daily Brief and future workspace. Record the provider,
  licensing, input checksum, price fixing time, acquisition time and method
  version. Use synthetic fixtures in source control unless redistribution is
  cleared. Carry both the provider date label and UTC fixing time; Coin Metrics
  daily `PriceUSD` labeled D fixes at the following UTC midnight.
- One explicit voice or typed request returns one result in the existing
  carousel. Put the daily price chart first, with the preceding 84-day closing
  high and low lines, 200-day moving average, provisional low, retest and
  reversed-signal markers. Give the cutoff, stance and next condition in text
  alongside an accessible chart summary. Reuse the existing graph/media result
  and authenticated asset path described by the
  [interface contract](https://github.com/Larryfix71566/jarvis-voice-ai/blob/00af821c18819bd6735240f2b588c8f521c908f1/docs/contracts/MORTIMER_INTERFACE_CONTRACTS.md);
  verify asset loading rather than assuming local file URLs work. Do not change the
  bar-only v1 chart contract. If the image cannot display, return the same
  figures and stance as text. No new permanent navigation.
- The rolling band excludes the current close. Use 200 consecutive closes
  through the current fix for the average. A recovery trigger requires both
  a close above the prior 84-day closing high and seven consecutive closes
  above their respective 200-day averages. Missing dates or insufficient
  warm-up make the affected signal unavailable. Track a provisional low and
  any later lower close; distinguish a partial recovery, a qualifying signal
  and a reversal. Historical lows are retrospective, and halving midpoints are
  context, not signals. Show historical misses and sample size, not an implied
  probability. Secondary ETF, macro, on-chain and sentiment evidence stays
  separately dated; social posts are leads, not indicators.
- **Exit:** Validate calculations against frozen reference values, including a
  later reversal and no look-ahead. On the identified Mac app and bot build,
  verify voice/typed parity, chart-without-Inspect, accessibility, text fallback,
  stale/missing data and intact approval and protected-content behavior. Larry
  records the gate before Option 3 starts.

#### Backtest of the recovery rule (amended 2026-11-26)

Larry asked for backtesting on 2026-11-26. TradingView has no data API, so it
stays an optional manual check; the backtest is the Option 2 calculator run
over full history, not a second implementation.

- **Data:** Coin Metrics community `PriceUSD` daily (CC BY-NC 4.0, no key, no
  cost). Its GitHub CSV archive covers 2010-07-18 to 2026-05-23 with no gaps
  but stopped updating on 2026-05-24; the tail comes from the keyless
  community API, unverified at writing. The first build step checks that
  endpoint and records whether `PriceUSD` is still offered after Coin Metrics'
  announced community-data retirements (Talos, 2025-10-27); if not, use the
  free CM Reference Rate and record a method change. Pin the joined file as
  the snapshot above. Run a one-time Bitstamp daily-close comparison as a join
  check only; never mix series. Keep real data out of git; commit the
  manifest, checksum and synthetic fixtures.
- **Replay:** for every fix time after warm-up, call the same calculator with
  only rows whose fix time is at or before it, and store each day's state.
  Reports come only from that table. A faster incremental path must match the
  truncated call on sampled dates. A future-perturbation test (change every
  price after a date; the state at that date must not change) proves no
  look-ahead. The replay uses the provisional low; the retrospective low is
  report-only.
- **Cycle definition:** a bear starts at the first close at least 50% below
  the prior all-time closing high and ends at the next new high. Through
  2026-05-23 that gives seven completed bears, three since 2014.
- **Report:** one row per bear: start, low (marked retrospective), broken
  provisional lows, first partial recovery, first qualifying signal, delay
  and percentage above the low, reversals, the close 180 days after the signal
  and the worst drawdown inside it (unfinished until 180 days pass). Totals
  give cycles, signals, reversals, signals lower after 180 days, data range,
  snapshot checksum and method version, plus every firing outside a bear.
  Counts with sample size only; never an implied probability.
- **Overfitting guard:** the 84-day, seven-close, 200-day and 180-day values
  are fixed as written before the first run. The backtest has no tunable
  parameters and the product has no parameter sweep. A later rule change is a
  written plan change, decided on data through 2018 and reported separately
  for 2019 onward.
- **Exit:** the Option 2 exit above, plus synthetic series (flat, V-shaped,
  slow grind, reversal), rule edges (equal is not above, six closes is not
  seven, current close excluded), missing dates, checksum refusal and
  card/brief/replay parity for the same fix.

#### Second indicator: price against the 4-year average (amended 2026-11-26)

Larry asked on 2026-11-26 to test a claim from a paid trade-alert seller's
video: dips below the 4-year moving average marked buying zones. It is a lead
under test, not a trusted signal.

- **Definition:** the mean of the previous 1,460 daily closes, current close
  excluded; the indicator is the close's distance from it. Same calculator
  module, replay and future-perturbation test as the recovery rule. Warm-up
  means it starts on 2014-07-17 for Bitcoin and is unavailable before.
- **Report:** one row per episode below the line (episodes split by a 90-day
  gap): first and last close below, days below and longest run, further
  drawdown before the turn, closes 180 and 365 days after the first close
  below ("unfinished" until then), and every bear it missed, with totals,
  data range and checksum. Counts with sample size only. The 365-day horizon
  is fixed for this indicator only, before the real run.
- **Orientation probe (unpinned CSV, not committed):** five episodes since
  2014 (January and August 2015, March 2020, June 2022 to March 2023, June to
  October 2023); all higher 365 days later, one lower at 180 days, a further
  22% fall after the first 2022 close below; it missed the 2018 bear (4.5%
  above the average at the low).
- **200-week variant:** the previous 1,400 closes, reported beside it in the
  backtest only; the product shows the 4-year average alone.
- **Total crypto market cap:** optional and not built. No free, verified
  daily history source was found; a claim must name its source and cost
  first, and the series is never mixed with Bitcoin's.
- **Where it shows:** a line on the workspace's long-range chart, a context
  line on the card and in the Daily Brief ("Bitcoin is X% above/below its
  4-year average") from the daily fix. Never a buy signal and never an input
  to the stance.
- **Exit:** window excludes the current close; fewer than 1,460 closes is
  unavailable; equal is not below; no look-ahead; card, brief and replay
  agree on one fix.

#### Daily Brief: One Bitcoin recommendation

After the Option 2 card, add a separately gated section to the **existing**
Daily Brief; it does not wait for Option 3. Use the same local calculation
from public data. Give a concise market stance (**Wait for confirmation**,
**Watch the recovery**, or **Recovery rule met**), the main reason, one
condition that would change it, and the UTC cutoff. Lead with a change,
broken provisional low, or reversal; otherwise label the stance unchanged.
A trigger is not proof of a bull market. Do not use holdings, suggest position
sizes or prices to trade at, or place orders. If spoken, read the stance and
one next check under the existing protected-output rules.

Enable only after testing a current-data path and setting a provider-specific
grace window. A missed daily fix beyond that window yields **No fresh call**
and the last verified cutoff, not a recycled recommendation. Delayed secondary
feeds can be omitted or labeled with their own cutoff. Bitcoin failure must not
hold up mail, calendar, or the rest of the brief. Keep confidential brief
inputs and outputs on their existing path; the market tool receives no mail or
calendar payload, no cloud model gets the combined brief, and the public
composed-answer path cannot carry confidential results. Reuse the existing
cadence, with no separate notifications or schedule. Verify all stances,
reversals, unchanged and missing data, card/brief parity for the same fix,
and isolation from other brief sections.

**Frozen acceptance example (not a current recommendation):** “Wait for
confirmation. The July low is still provisional. Watch for seven closes
above the 200-day average and a close above the prior 84-day high. Data:
November 23, 2026, 00:00 UTC.” The frozen fix is $61,103.71; its 200-day
average is $72,319.11 and prior 84-day closing high is $86,520.80.

**Additions (amended 2026-11-26):** Larry asked that what the backtest and
live price add reach the brief. The rules above still bind: one stance from
the daily fix, no holdings, sizes, trade prices or orders, and a Bitcoin
failure never holds up the brief. Defaults:

- **Progress toward the rule (on):** closes above the 200-day average out of
  seven and the prior 84-day closing high to beat, from the daily fix.
- **History clause (on change days only):** when the stance changes, a
  provisional low breaks, the rule fires or a signal reverses, one clause of
  backtest counts with the sample size and data range (for example, fired
  after N of M past bears; K were lower 180 days later). Never a percentage
  chance.
- **Last price (on):** one public fetch while the brief is built, with its
  venue and time, labelled as not a close and never used for the stance. It is
  omitted as "live price unavailable" after a 5-second timeout and never
  delays the brief.
- **Cycle age (off):** days since the last halving against past cycles at the
  same age; context only.
- **4-year average (on):** one context line, distance from the 4-year
  average at the daily fix; never a buy signal or a stance input.
- **Spoken:** still the stance and one next check only.

#### Option 3: Native Mac workspace

Open from the Bitcoin result first; a command-palette entry can follow. Put
charts above the evidence and sources:

1. **Current bear:** Default view, with toggles for price, closing-high and
   closing-low lines, and the moving average. Surface the provisional low,
   retests, prior signal reversals and current rule state.
2. **Past recoveries:** Separate historical lows from first qualifying signals;
   show delay, price difference and available 180-day outcomes, including
   failures. Do not grade an unfinished horizon.
3. **Halving cycles:** Compare cycles at the same age. Label observed versus
   estimated calendar midpoints and distinguish them from the mined halfway
   block. Do not use either midpoint as a trading signal.

Review and separately claim a bounded, versioned, read-only native series
payload. Keep v1 bar charts unchanged and fall back to the Option 2 card and
text for older clients. Verify keyboard and VoiceOver access, large text,
contrast, narrow windows, and performance against the existing Mac gates.
iPhone follows separately after its result transport and device acceptance.

Use fresh owner/branch/scope claims before code, including any shared renderer
or routing handoff. A separately scoped public refresh may atomically replace
a validated local snapshot; on failure retain the last known good snapshot
and show its age. Keep rollback independent of other routing and preserve the
card fallback. No accounts, exchange credentials, orders, background
monitoring, deployment or harness-controller changes are part of this design.
The 2026-11-26 live price layer below changes the background-monitoring line
only as far as polling while the workspace is on screen and single fetches
for a card request or brief.

**Live price layer (amended 2026-11-26):** Larry asked for current pricing
shown as a graph next to the snapshot charts.

- Draw a live point and a "today so far" candle at the right edge of the daily
  chart and the halving-cycle graphs, styled apart from closed days, labelled
  with venue and time, with a stale warning after 2 minutes without an update
  and "No live price" when the feed fails. Snapshot series are unchanged.
- The Option 2 card makes one fetch per request and shows a "last price" line;
  it does not poll.
- Default feed: Kraken public Ticker (`/0/public/Ticker`, no authentication
  declared, today's open/high/low start at midnight UTC, matching the daily
  fix day). Fallback: Coinbase Exchange public ticker (documented public limit
  10 requests per second per IP). Poll every 30 seconds only while the
  workspace is on screen; stop when hidden, minimised or closed. No background
  task, schedule or notification. Check both venues' terms at claim time.
- A live price is never a close: stance, rule, backtest and brief stance read
  daily closes only. After the UTC day changes the candle reads "awaiting
  official close" until the next validated daily fix.
- **Exit:** feed down, stale and malformed replies; polling stops when hidden;
  changing live values moves no computed state; every live value shows venue
  and time.

#### Dashboard charts and reference bands (amended 2026-11-27)

Larry asked on 2026-11-27, in his Claude Duet channel, for charts for the
Bitcoin data (21:41:16 UTC, "I want some charts/dashboards for the bitcoin
data as well"), for upper and lower bounds on the chart (21:43:05 UTC). Offered
the power-law corridor, the rainbow chart, Mayer Multiple bands and Bollinger
Bands, he answered "Add each of the are beneficial" (21:44:40 UTC). He agreed
to a short brief with the charts on a dashboard (21:46:03 UTC, "Agreed. I like
to see axis data for each for reference") and asked for these to be added to
Mortimer (21:47:05 UTC). The brief layout itself is a WS-13 change, proposed
for the mail, calendar and brief plan §R.0g in PR #428. A test stand-in of the dashboard,
built outside Mortimer from this section's rules, is the prototype; nothing
here depends on it. He then asked for halving markers on the chart (22:06:49
UTC, "On the bitcoin chart add indicators for each halving and the halfway
point between halvings"), and on 2026-11-28 answered "All defaults" (15:31:27
UTC) to the open choices in this section and the two below.

**Rule that binds every band:** the four bands are reference lines drawn on
charts. They are never inputs to the stance, the recovery rule, the 4-year
average line, the backtest or the history clause, and the brief's stance text
never names a band. A band is computed only from validated daily closes of the
pinned snapshot above, never from a live price, and draws nothing where its
window or warm-up is incomplete. No band label says buy, sell, cheap, expensive
or any equivalent.

**Three charts.** One plain line of text under each chart says where the
latest close sits; that line is also the chart's accessible summary.

1. **Cycle view (all history, log price).** Daily closes from the first
   snapshot row, the power-law corridor's floor and ceiling, and the rainbow
   zones between them, and the halving markers below. Plain line, for
   example: "Low (zone 2 of 7): the close sits 28% of the way from the
   power-law floor ($29,505) to the ceiling ($372,161)." (Figures from the
   test stand-in's 2026-11-27 fix, not reproduced here.)
2. **Stance view (last 365 days).** Daily closes, the 200-day average and the
   prior 84-day closing high exactly as Option 2 defines them, and the Mayer
   bands. Plain line, for example: "The close is 0.84x its 200-day average."
3. **Short-term view (last 90 days).** Daily closes and the Bollinger Bands.
   Plain line, for example: "The close is inside the bands, in the lower
   third."

**Axes on every chart.** Larry asked to see the axis data on each chart. Every
chart has a title, a labelled date axis with tick values (years on the cycle
view, months on the other two), a labelled USD price axis with tick values in
dollars, a legend naming every line and band, and a footer with the source and
the daily fix it was drawn from. The cycle view's price axis is logarithmic,
says so in its label, and puts ticks at round values that stay readable at
the narrowest supported window. Tick labels never overlap or truncate.

**Halving markers (cycle view only).** A solid vertical line at each halving,
dated by the UTC day its block was mined: block 210,000 on 2012-11-28,
420,000 on 2016-07-09, 630,000 on 2020-05-11 and 840,000 on 2024-04-20. A
dotted vertical line at the calendar midpoint between two consecutive
halvings, rounded down to the day: 2014-09-18, 2018-06-10, 2022-05-01 and
2026-04-16. The next halving (block 1,050,000) is drawn as a dashed line at
its estimated date, about 2028-04-11, and labelled "est."; the latest
midpoint depends on it, so it is labelled "est." too. The halving table and
the estimate are fixed constants in the method version, each recorded with
its source (the block's own timestamp; for the estimate, the tip height, the
date it was read and the blocks left at the 10-minute target). They change
only through a reviewed change, never at runtime, and Mortimer adds no
blockchain data source for them. The chart note says the next halving and the
latest midpoint are estimates. Markers are reference lines like the bands:
never stance inputs, and absent from the stance and short-term views, where
at most one would show. Tags shorten on narrow windows (halving year only on
the narrowest) and never overlap.

**Decided parameters.** Claude proposed these and Larry chose them on
2026-11-28 (15:31:27 UTC, "All defaults", Claude Duet channel). Each is a
fixed, written parameter, never tuned against the backtest.

- **Power-law corridor:** both lines are refitted at each daily fix over
  every snapshot close through the fix, with x = log10(days since 2009-01-03)
  and y = log10(close). The floor is an ordinary least-squares fit of y on x
  over every close, shifted down to touch the lowest close relative to that
  fit. The ceiling is an ordinary least-squares fit through each halving
  cycle's highest close (cycles split at the halving dates above), shifted up
  to touch the highest of those relative to its own fit. By construction no
  close sits below the floor or above the ceiling; the chart says so, says
  the current cycle's high can still change, and describes the corridor as a
  fit to the past, not a forecast. Coefficients, the closes that set each
  shift and the cycle highs are recorded with the output. Why the ceiling has
  its own fit: on the test stand-in, offsetting the floor's fit by its
  largest residual let one June 2011 spike put the ceiling near $2.2 million
  (orientation, not reproduced here). Not chosen: published fixed
  coefficients from a third-party model.
- **Rainbow zones:** seven zones of equal width in log price between that
  floor and ceiling, numbered 1 (lowest) to 7 and named by position only:
  Floor zone, Low, Lower middle, Middle, Upper middle, High, Ceiling zone.
  No trading names (the popular chart's labels such as "fire sale" are not
  used). Seven matches the test dashboard; the earlier draft of this
  section said nine.
- **Mayer bands:** 0.8x and 2.4x the 200-day average defined in Option 2
  (no second average). The plain line gives the close's Mayer Multiple
  (close divided by that average) to two decimals.
- **Bollinger Bands:** a 20-close simple average through the fix, plus and
  minus 2 population standard deviations of the same 20 closes.

**Where it shows.** The three charts are a dashboard that opens to the latest
validated daily fix every time, from the brief's Bitcoin section, the Option 2
result and the command palette. Decided (Larry, 2026-11-28, "All
defaults"): the dashboard is the Option 3 workspace's default view, ahead of
its current-bear, past-recoveries and halving-cycle views, and it uses the same reviewed, versioned native series
payload; the v1 bar-only chart contract does not change. Until Option 3 lands,
the brief and the Option 2 card are unchanged and show no dashboard control.
Not chosen: an earlier dashboard result in the carousel, rendered as chart
images through the existing graph/media asset path. The dashboard
holds public market data only: no mail, calendar or other brief content
reaches it, and the market tool still receives no brief payload. The live
price layer may draw its live point on the stance and short-term views; it
moves no band, line or plain-line text.

- **Exit:** frozen reference values for each band on synthetic series and on
  the pinned snapshot's fix of 2026-11-23; every band unavailable, not zero,
  before its warm-up (200 closes for Mayer, 20 for Bollinger); a parameter-perturbation test (change every band
  parameter; stance, rule state, 4-year line, backtest output and brief stance
  text are byte-identical); a live-price test (changing live values moves no
  band); every chart shows labelled axes with tick values, a legend, the
  source and the fix on the identified Mac build, including the narrowest
  window, large text and VoiceOver reading the plain line; the plain line and
  the chart agree for the same fix; no band label carries a trading word;
  halving markers sit on the four table dates and the midpoints computed from
  them, the next halving and latest midpoint carry "est.", and no marker tag
  overlaps another at the narrowest window; and card, brief and dashboard
  show the same fix.

#### Daily Brief: days like today and levels to watch (amended 2026-11-27)

Larry asked on 2026-11-27 whether the data supports a forecast. The answer
was that it does not, and two daily brief lines were offered instead; he
replied "Add both to the plan" (23:02:21 UTC, Claude Duet channel).
Both join the 2026-11-26 Additions above, under the same rules: they come from
the daily fix, never from a live price; they are never stance inputs; they say
nothing about buying or selling, sizes or prices to trade at; a failure omits
the line and never holds up the brief; and the spoken brief is still the
stance and one next check only.

- **Days like today (on, daily).** The ratio is the close divided by the
  200-day average defined in Option 2. A matching day is any past fix whose
  ratio lies within a band around today's ratio. Consecutive matching days
  form a stretch; a gap of more than 30 days without a matching day starts a
  new stretch. Each stretch is scored once, from its first matching day: it
  is higher at a horizon when the close that many days later is above that
  first close (equal is not higher). A stretch counts at a horizon only when
  that full horizon has passed by today's fix, so the counts can differ by
  horizon. Brief line, counts and sample size only, never a percentage or a
  chance: "Days like today (0.84x the 200-day average): since 2011, higher 30
  days later in 8 of 21 past stretches, 90 days in 12 of 21, a year in 10 of
  19. This describes the past; it is not a forecast." The dashboard's stance
  view also shows each horizon's 10th-to-90th percentile range and median
  change; the brief line does not. Same calculator, replay table and
  future-perturbation test as the backtest.
- **Levels to watch (on, daily).** Two prices, both existing stance inputs
  recomputed at each fix: the 200-day average (a close above it meets the
  first condition of the recovery rule) and the provisional low (a close
  below it breaks that low, which the brief already leads with). Brief line:
  "Levels to watch: a close above $71,912.30 (the 200-day average) or below
  $58,525.08 (the provisional low)." When the close is already above the
  200-day average, the upper level is the prior 84-day closing high instead;
  when it is above both, the line gives the provisional low alone. The line
  never offers a level already crossed, and no other level is added.

**Decided parameters** (proposed by Claude, chosen by Larry on 2026-11-28,
15:31:27 UTC, "All defaults"): a band of today's ratio plus or minus 0.04
(0.80x to 0.88x when today is 0.84x); the 30-day gap that splits stretches; scoring from each
stretch's first day; horizons of 30, 90 and 365 days, fixed before the first
real run and never tuned; and a floor of five scored stretches, below which
the line reads "Days like today: too few past stretches to count".

**Orientation figures (unpinned, not committed).** The figures in the
examples above came from the channel's test stand-in on 2026-11-27, run over
Coin Metrics daily closes through the 2026-11-26 label (ratio 0.84x, first
matching day 2011-09-06): higher in 8 of 21 stretches at 30 days (10th to
90th percentile -24% to +28%), 12 of 21 at 90 days (-42% to +60%) and 10 of
19 at 365 days (-50% to +163%, median +51%). The levels were $71,912.30 and
the provisional low of $58,525.08 (Coin Metrics label 2026-06-30, fixed at
2026-07-01 00:00 UTC). This PR did not reproduce them; the first build step
recomputes them on the pinned snapshot and records any difference.

- **Self-check fixture.** Two parts, both committed with expected values
  written before the code:
  1. **Synthetic series:** built so that the expected answers are known by
     construction: three stretches split by gaps longer than 30 days, two
     runs of matching days split by a gap of exactly 30 days (one stretch),
     a stretch whose 365-day horizon runs past the series end (counted at 30
     and 90 days only), a close exactly equal 30 days later (not higher), a
     ratio exactly on the band edge (inside), and fewer than five stretches
     in a variant (the "too few" line). For levels: a series whose close sits
     between the two levels, one above the 200-day average (the line names the
     84-day high), one above both (the provisional low alone), and one where the provisional low has
     just broken and a new one starts.
  2. **Frozen fix:** at the 2026-11-23 fix already frozen above ($61,103.71
     close, $72,319.11 200-day average), the confirm level equals that
     average to the cent, the invalidate level equals the provisional low
     recorded when the snapshot is pinned, and the ratio (0.845, to three
     decimals) and stretch counts are recorded with the snapshot checksum.
     The daily self-check refuses to publish either line when a recomputation
     of this fix does not match, and says so in place of the line.
- **Exit:** the fixture passes; no look-ahead (future-perturbation test);
  neither line moves the stance or any other brief line when its parameters
  change; the brief line never carries a percentage; card, brief, dashboard
  and replay agree on the same fix.

#### Daily Brief: trend regime line (amended 2026-11-27)

Larry asked on 2026-11-27 for a bear trigger to match the bull one. A
symmetric regime rule was proposed, and he replied "Add it to the plan"
(23:04:19 UTC, Claude Duet channel). It is one more daily brief line, under
the same rules as the Additions above: daily fix only, never a live price, no
buying or selling language, sizes or prices to trade at, a failure omits the
line, and the spoken brief is unchanged.

- **Rule.** The regime turns **Bull** after seven consecutive closes above
  their respective 200-day averages (Option 2's average) and **Bear** after
  seven consecutive closes below them. Otherwise it keeps its prior state.
  Equal is neither above nor below and resets neither count. Before the
  first flip after warm-up (200 closes for the average, then seven more) the
  regime is unavailable, not assumed.
- **Brief line.** The current regime, the date and close of the last flip,
  the level that would flip it and progress toward it, for example: "Trend
  regime: Bear since November 18, 2026 ($62,897). It turns Bull after 7
  straight closes above the 200-day average ($71,912.30); 0 of 7 so far."
  The dashboard's stance view shades Bull and Bear periods and marks each
  flip.
- **Relation to the stance.** The Bull flip is the first half of the
  recovery rule, but the regime is a label shown beside the stance, not an
  input to it: a Bull regime does not mean "Recovery rule met", and the
  existing caution holds that a trigger is not proof of a bull market. The
  stance rules, backtest of the recovery rule and history clause are
  unchanged.
- **Backtest.** Same calculator, replay table and future-perturbation test
  as the recovery rule. The report lists every flip (date, close, direction),
  how many flips moved in their own direction before the next flip, and the
  compounded change while Bull and while Bear, with counts and the data
  range, never as an implied probability.

**Decided** (proposed by Claude, chosen by Larry on 2026-11-28, 15:31:27
UTC, "All defaults"):
- the seven-close hold, fixed before the first real run and never tuned;
- the regime stays a label beside the stance, not a stance input; making it
  an input would change the stance rules and needs its own plan change and
  backtest under the overfitting guard;
- the labels are "Bull" and "Bear". The plan's caution about calling a bull
  market still holds: the line names the regime and never says "bull
  market".

**Orientation figures (unpinned, not committed).** From the channel's test
stand-in on 2026-11-27, over Coin Metrics daily closes 2012-01-01 to the
2026-11-26 label: 32 flips, of which 12 of the 31 completed ones moved in
their own direction before the next; compounded change about 12,000x while
Bull and 0.95x while Bear. Alternatives tested the same way: a single close
across the 200-day average gave 104 flips; a 50-day/200-day crossing gave 25
flips but rose about 2x while Bear, so it turned later. Last flips: Bull at
the 2026-08-25 close of $78,601 and Bear at the 2026-11-18 close of $62,897.
This PR did not reproduce them; the first build step recomputes them on the
pinned snapshot and records any difference.

- **Self-check fixture.** Committed with expected values written before the
  code: a synthetic series with a clean Bull flip on the seventh close, six
  closes above followed by one below (no flip), a close exactly equal to the
  average inside a run, a Bear flip, a whipsaw that flips twice inside 20
  days, and a series too short for warm-up (unavailable). At the frozen
  2026-11-23 fix, the regime, last flip date and close, and the count toward
  the next flip are recorded with the snapshot checksum; the daily self-check
  withholds the line, and says so, when a recomputation of that fix differs.
- **Exit:** the fixture passes; no look-ahead; changing the hold length moves
  no stance, rule state or other brief line; the line never carries buying
  or selling language; card, brief, dashboard and replay agree on one fix.

#### Daily Brief: plain-English summary (amended 2026-11-30)

Larry read a short, plain-English Bitcoin summary in his Claude Duet channel
on 2026-11-30 and asked for it in the brief ("Add this easy to understand
summary to our daily at the beginning of the bitcoin section", 17:46:26 UTC)
and in this plan ("Add it to Mortimer plan", 17:48:16 UTC). It joins the
Additions above under the same rules: daily fix only, never a live price;
never an input to the stance; no holdings, sizes, prices to trade at or
orders; a failure omits it and never holds up the brief; and the spoken brief
is still the stance and one next check only. The summary is not spoken.

- **Position.** First thing under the Bitcoin heading, ahead of the stance,
  its reason, the next condition, progress and every other Bitcoin line
  above. Those lines are unchanged and still follow it, so a reader who wants
  the detail still has it; the summary repeats some of their figures in
  plain words on purpose.
- **Shape.** One headline sentence, five labelled bullets in this order, and
  one closing line:
  1. **Last close** (renamed 2026-12-03 from "Where it is"): the latest
     daily close and its move from the close before, for example "closed at $61,100, up 2% from the day before."
  2. **The line that matters:** the provisional low in dollars, described as
     the lowest daily close of this downturn with the day it was set, and the
     close's distance above it.
  3. **If it closes below:** "the 'bottom is in' idea is off, and a lower
     bottom is back on the table." On the day the low breaks, this bullet
     says so instead and gives the new low being tracked.
  4. **What would be good news:** a close above the 200-day average
     (Option 2's), in dollars, called "its average over the last 200 days",
     with the close's distance below it. When the close is already above
     that average, the bullet gives the progress toward the recovery rule in
     words (for example "3 of the 7 straight closes above it that would
     count") and the prior 84-day closing high to beat; when both are met, it
     says the recovery rule is met. This mirrors "Levels to watch": it never
     names a level already crossed.
  5. **Big picture:** where the close sits by its own history, from the
     rainbow zone at the same fix in the position words below (for example
     "lower middle by its own history, 3rd lowest of 7 bands"), and the trend
     as "down" or "up" from the trend regime line's Bear or Bull. With no
     regime yet, the trend clause is left out.
  The closing line restates the stance in plain words: **Wait for
  confirmation** reads 'So the call is still "wait": no recovery signal yet,
  and the low hasn't broken' (or "...and the low has broken, so a new low is
  being tracked" on that day); **Watch the recovery** reads 'So the call is
  "watch": it is above its 200-day average, with N of 7 straight closes so
  far'; **Recovery rule met** reads "The recovery rule is met. That isn't
  proof of a lasting rise." **No fresh call** replaces the whole summary with
  one sentence naming the last verified close and its date; it never shows a
  stale summary.
- **Headline.** Says what changed when something did, using the stance's
  existing lead rule: the stance changed, the provisional low broke, the
  close crossed the 200-day average, the recovery rule fired or a signal
  reversed. Otherwise it says nothing has changed, for example "Bitcoin is
  holding above its line in the sand, and nothing has changed." The bullets
  are reworded on those days as described above; on other days only the
  figures move.
- **Position words.** Bands 1 and 2 are "low", 3 "lower middle", 4 "middle",
  5 "upper middle", and 6 and 7 "high", always followed by "by its own
  history" and the band's rank ("2nd lowest of 7 bands"). These follow the
  zone names already decided above. The band rule above still binds: no
  "cheap", "expensive", "buy", "sell" or any equivalent; the summary is not
  stance text, and the zone it names never feeds the stance.
- **Numbers.** Every figure comes from the same daily fix as the rest of the
  section, never the live last price. Dollars are rounded to the nearest
  $100 and percentages to whole numbers, half away from zero; distances are
  computed from unrounded values as (close minus level) divided by level.
  A distance that rounds to 0% reads "less than 1%". The day of the low is
  the provider's date label, which for a 00:00 UTC fix is the US Eastern
  calendar day of that close (so the 2026-06-30 label reads "June 30"; the
  frozen stance example above, which names the fix month, is unchanged).
- **Plain words only.** The summary never says "200-day MA", "moving
  average", "Mayer", "provisional low", "regime", "rainbow", "power law",
  "fix" or "UTC"; the lines under it keep their exact terms.
- **Worked example (frozen fix, not a current recommendation).** At the
  2026-11-23 00:00 UTC fix frozen above (close $61,103.71, 200-day average
  $72,319.11), with the close before $60,122.61, the provisional low
  $58,525.08 from the 2026-06-30 label, the close in rainbow band 3 of 7 and
  the regime Bear since 2026-11-18:

  > Bitcoin is holding above its line in the sand, and nothing has changed.
  >
  > - **Last close:** closed at $61,100, up 2% from the day before.
  > - **The line that matters:** $58,500, the lowest daily close of this
  >   downturn, set on June 30. It's 4% above that.
  > - **If it closes below:** the "bottom is in" idea is off, and a lower
  >   bottom is back on the table.
  > - **What would be good news:** a close above $72,300, its average over
  >   the last 200 days. It's 16% below that now.
  > - **Big picture:** lower middle by its own history (3rd lowest of 7
  >   bands), and the trend is down.
  >
  > So the call is still "wait": no recovery signal yet, and the low hasn't
  > broken.

  The prior close, provisional low, band and regime in this example come
  from the channel's test stand-in over Coin Metrics daily closes and were
  not reproduced in this PR (the close sits 29% of the way up the corridor,
  just above the edge between bands 2 and 3); the first build step recomputes them on the pinned snapshot
  and records any difference with the snapshot checksum.
- **Self-check fixture.** Committed with expected text written before the
  code: the worked example above at the frozen fix, word for word; a
  synthetic series for each change day (low broken, 200-day average crossed,
  stance changed to each value, rule fired, signal reversed); a close above
  both levels; rounding edges (a distance of exactly 0.5%, one that rounds to
  0%, and a dollar figure ending in exactly $50); a band on each position
  word; no regime yet; and a missed fix (No fresh call). The daily self-check
  withholds the summary, and says so, when a recomputation of the frozen fix
  differs.
- **Exit:** the fixture passes; changing the live last price changes no word
  of the summary; changing the summary's wording or rounding moves no stance,
  rule state or other brief line; no word from the plain-words or band lists
  above appears; every figure in it equals, after rounding, the figure for
  the same fix in the lines under it (levels to watch, progress, regime, 4-year
  line); it is the first Bitcoin line at the narrowest supported Mac window
  and at large text; and card, brief, dashboard and replay agree on one fix.

#### Daily Brief: morning price block (amended 2026-12-03)

On 2026-12-03 the brief's test stand-in in Larry's Claude Duet channel
reported the 00:00 UTC close ($58,913.25) as where Bitcoin was, while the
channel's later check found it had fallen about 10% overnight, to a low near
$52,500 at 4:57 AM Eastern (as reported by Admirals, citing Kraken), below
the $58,525.08 provisional low. Larry asked to "at least look at pricing [in]
the morning too and provide what additional insight we can from that
additional data" (14:09:40 UTC). Claude proposed the block below, kept out of
the stance, and asked whether it should go in the test brief, this plan or
both; he answered "Both" (14:12:40 UTC). Those figures came from news
write-ups read in the channel and were not reproduced in this PR.

The rules of the Additions above still bind: one stance from the daily fix,
no holdings, sizes, prices to trade at or orders, a Bitcoin failure never
holds up the brief, and the spoken brief is still the stance and one next
check only. This block is not spoken; changing that needs its own plan change.

- **Hard rule: the morning price is never a close.** It never changes the
  stance, the stance history, the stored daily closes, the provisional low
  being tracked, the trend regime, progress toward the rule, levels to watch,
  days like today, the history clause, the backtest or the replay. The stance
  stays close-based. The "if it closed here" line below is computed and shown,
  never stored, never written to history or replay, and never shown as the
  stance.
- **Replaces the last price line.** This block replaces the 2026-11-26
  **Last price** line. Its fetch, venue, 5-second timeout and "never delays
  the brief" rule carry over unchanged.
- **Content.** Under the label **This morning**:
  1. The latest price, its time (the fetch time in the Mac's local time) and
     venue, and its change from the last daily close, for example "$55,000 at
     8:00 AM (Kraken), down 10% from last night's close of $61,100."
  2. The low and high since that close, for example "Since then: low $54,200,
     high $61,400."
  3. Where the price sits against three existing levels, each with its
     distance: the provisional low, the 200-day average (Option 2's) and the
     Mayer 0.8x band (0.8 times that average, as in the dashboard bands).
     Equal is neither above nor below and reads "at".
  4. **If it closed here:** the stance the existing rules would give with
     this price taken as the close for the current UTC day, labelled
     provisional, with the time of that close in the Mac's local time (00:00
     UTC is 7 PM Eastern in standard time, 8 PM in daylight time). For
     example: 'If it closed here: the low would break and a new low would be
     tracked; the call would stay "wait". This counts only at tonight's 7 PM
     close.'
  5. **Why it moved** (only when the move exceeds 3% either way): one line
     naming the outlet and its time and giving its account as that outlet's
     claim, for example "<outlet> says <reason> (<time>)." It comes from one
     public search through the existing mcp-web `web_search` tool; the query
     carries only public terms (Bitcoin, the direction and the date), never
     mail, calendar or any other brief content, and only the public search
     result is summarised. When no source names a cause, or the search does
     not answer within 5 seconds, the line reads "Why it moved: no reported
     reason found yet." It never delays the brief.
- **Words.** The block uses the plain-English summary's plain words and
  rounding (dollars to the nearest $100, whole percentages, "less than 1%",
  distances from unrounded values), so it says "the lowest daily close of
  this downturn" for the provisional low, "its average over the last 200
  days" for the 200-day average and "0.8 times that average" for the 0.8x
  band. The band rule binds: no "cheap", "expensive", "buy", "sell" or any
  equivalent, and no price to trade at.
- **Placement.** The move is (price minus last close) divided by last close,
  from unrounded values.
  - **More than 3% either way** (exactly 3% is not more): the block goes
    first under the Bitcoin heading, ahead of the plain-English summary, and
    the summary's headline and closing line lead with the overnight move and
    say it counts only at a daily close. For example, headline: "Bitcoin is
    down 10% since last night's close, to about $55,000, below its line in
    the sand. That only counts if it closes there tonight at 7 PM." Closing
    line, after the existing stance wording: "This morning's drop changes
    that only if it holds to tonight's close." (or "rise" for a move up).
  - **Otherwise:** the summary stays first and unchanged, and the block goes
    after the detailed Bitcoin lines, where the last price line was.
- **Summary changes.** The plain-English summary's first bullet is renamed
  **Last close** (never "Where it is"); its figures are unchanged. Every
  summary bullet still comes from the daily fix. The one exception to the
  2026-11-30 "daily fix only, never a live price" rule is the headline and
  closing line on a day the move exceeds 3%, which name this block's move and
  price and nothing else. The worked example above reads "Last close:" in its
  first bullet; nothing else in it changes, because its move is under 3%.
- **Data.** Mortimer on the Mac takes the price from the venues the live
  price layer above already names: Kraken public Ticker first, Coinbase
  Exchange public ticker as the fallback, one fetch each at most, no
  authentication, venue terms checked at claim time. Kraken's "today" low and
  high start at midnight UTC, the same instant as the daily fix, so they are
  the low and high since the close. A fallback reply's range is used only if
  it is measured from 00:00 UTC; a rolling 24-hour range is never shown as
  "since the close", and without a matching range the line reads "Range since
  the close unavailable." When the daily fix is missing (**No fresh call**),
  the block measures from the last verified close and names its date.
- **No price.** When both venues fail, time out or reply with a missing,
  non-numeric or non-positive price, the block is one line, "Morning price
  unavailable; the figures below are from last night's close", and the
  summary keeps its close-based headline. An overnight move cannot be shown
  that day, and the brief says so rather than implying nothing changed.
- **Worked example (frozen fix, hypothetical morning price, not a current
  recommendation).** At the 2026-11-23 fix frozen above (close $61,103.71,
  200-day average $72,319.11, so the 0.8x band is $57,855.29) with the
  provisional low $58,525.08, and a hypothetical Kraken price of $55,000.00
  at 8:00 AM with a low of $54,200 and a high of $61,400 since the close (a
  move of -9.99%, so the block leads):

  > **This morning:** $55,000 at 8:00 AM (Kraken), down 10% from last
  > night's close of $61,100. Since then: low $54,200, high $61,400.
  >
  > - Below the lowest daily close of this downturn ($58,500) by 6%.
  > - Below its average over the last 200 days ($72,300) by 24%.
  > - Below 0.8 times that average ($57,900) by 5%.
  > - **If it closed here:** the low would break and a new low would be
  >   tracked; the call would stay "wait". This counts only at tonight's
  >   7 PM close.
  > - **Why it moved:** <outlet> says <reason> (<time>).

  The summary under it then opens "Bitcoin is down 10% since last night's
  close, to about $55,000, below its line in the sand. That only counts if
  it closes there tonight at 7 PM." Its bullets keep the frozen close
  figures, with "Last close: closed at $61,100, up 2% from the day before."
  The distances were computed in this PR from the frozen figures above
  (-9.99%, -6.02%, -23.95%, -4.94%); the morning price, range and cause are
  invented for the example.
- **Self-check fixture.** Committed with expected text written before the
  code: the worked example above, word for word apart from the news line; a
  move of exactly +3.00% and -3.00% (block after the detail lines, summary
  unchanged) and of +3.01% and -3.01% (block first, headline and closing line
  lead with the move); a price exactly equal to each level ("at"); a price
  below the provisional low (the line says the low would break); a price
  above the 200-day average with N closes already above it (the line counts
  N+1 of 7, provisional); Kraken timing out and Coinbase answering, with and
  without a range from 00:00 UTC; both venues failing (unavailable line); a
  malformed reply; the news search timing out and finding no cause (each
  gives the "no reported reason" line); and a missed fix (measured from the
  last verified close, named by date).
- **Exit:** the fixture passes; changing the morning price changes no stance,
  history, stored close, regime, progress, level, days-like-today, history
  clause or detail line, and no summary word except the headline and closing
  line on a day the move exceeds 3%; the 2026-11-30 exit check that the live
  price changes no word of the summary is read with that exception; the
  block never delays the brief beyond its fetch and search timeouts; no word
  from the plain-words or band lists appears; every close figure in the
  block equals the same fix's figure in the lines under it; the block is
  readable at the narrowest supported Mac window and at large text; and
  card, brief, dashboard and replay still agree on one fix.

### 3.5 On-device transcription on the chosen Mac

**Outcome.** In local listening mode the microphone feeds a recognizer on the Mac. Mortimer finalizes each utterance locally, classifies its transcript, then admits eligible text to the existing reasoning route. Private or unknown text follows the existing local handling or refusal. The user can see where hearing, thinking and speaking each run. Local hearing can ship with the current reasoning route and local voice on a qualified Mac.

**Starting point.** On installed `next` commit `0d8449b6`, `jarvis/bot/pipeline.py` constructs Deepgram Flux directly. Local Kokoro already speaks the reply. WS-27 fixture preparation in [#522](https://github.com/Larryfix71566/jarvis-voice-ai/pull/522) provides development prompts and a paired trial schedule. A later implementer should pin the current commit and inspect the live audio transport, provider construction, settings, turn strategies and route labels before editing. The [T3 local voice plan](MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md) supplies the turn-order, pause and latency criteria; [release closure §10](MORTIMER_RELEASE_CLOSURE_PLAN.md#10-program-sequence-from-2026-11-29-ws-44) supplies the current speech architecture. Apply the chosen-host qualification in roadmap §5.1.

| Order and owner | Implementation and handoff | Evidence needed to advance |
|---|---|---|
| 1. Establish the baseline · WS-27 and WS-41 | Record the Mac, OS, app and backend identities, actual speech input and output routes, model versions and selected voice. Identify every recipient of audio before transcription, including WebRTC peers, signal/relay paths, diagnostics and any subprocess. Agree the comparison set, asset access, trial cap and budget with Larry. | A reproducible baseline, synthetic inputs, expected intents and arguments, and an inventory of which processes can receive audio. Use an eligible cloud baseline only with approved synthetic audio. |
| 2. Select the recognizer · WS-27 | Start with pinned local Whisper as the reference and Cohere Transcribe 2 Nano as the first challenger. Apply the existing screening and finalist procedure in §3.2.1, including its remaining comparators. Use the approved variants and cap at dispatch. Keep the router, local TTS voice and corpus fixed. Record acquisition source, license, artifact digests and offline loading procedure. | Paired dev, screening and held-out results, with errors on names, numbers, negation and corrections; latency from end of speech to useful audible playback; memory, swap and thermal load. Return a qualifying model and exact settings, or record why none qualified. |
| 3. Integrate local capture and turn detection · WS-43/44 with WS-01 | Put the cloud/local choice before the first microphone frame can leave the native app or trusted local backend. Constrain the local audio hop to the chosen Mac, including reconnects. Load the selected model and endpoint detector from pinned assets. Keep incompatible inference dependencies out of the bot environment. Bind interim and final events to the active session and turn; only the final can advance a request. Cancel pending recognition and discard late finals on interruption, disconnect or mode change. | Replay the same turn through the normal app entry point. Verify a pause within a sentence, correction, silence, echo, fast successive turns, mute, push-to-talk and interruption. One final per completed turn; cancelled or interim text triggers zero tools. |
| 4. Enforce privacy and truthful status · WS-01/05 with WS-42/44 | Classify the final text before any provider call. Keep existing source, approval and private-context rules. Surface the effective recognizer and locality separately from reasoning and TTS. A missing or corrupt model, startup race, overload or worker crash must stop local listening, show the reason and offer typing. Restoring service requires a fresh session binding. | Tests observe zero attempts to open a cloud speech connection during local mode, including failure and recovery. A synthetic private canary stays out of provider payloads, logs and telemetry; an eligible public control may use the authorized text route. A model failure cannot silently activate Deepgram. |
| 5. Qualify the installed Mac · WS-27 and WS-43/44 | Preinstall verified assets. With external networking blocked and loopback available, speak a novel phrase and verify the transcript locally. Repeat with networking available and observe outbound traffic from the app, bot, recognizer and descendants, including DNS and relay use. Isolate the hearing-only test from the permitted cloud-text control. Exercise wake, restart, reconnect, unavailable assets and combined ASR/router/TTS load. | Save content-free network evidence, negative controls that demonstrate observation works, exact source/configuration/model and installed app hashes, and route labels. Meet the existing T3 median VAD-stop to first-audio bound (baseline + 150 ms), WS-27 quality/load criteria, and spoken harness interruption limit (≤1.5 s **and** a completed interrupting turn). Repeat the chosen-host three-day reliability observation. |
| 6. Pilot and roll back · release owner and Larry | Package the approved model, validated settings and user-facing hearing status with the candidate. Reserve any new shared configuration in roadmap §3 before implementation. Record the exact installed artifact and settings used for acceptance. Pilot with the current Mac microphone and playback devices. | Larry reviews the results and decides rollout. Rehearse recovery with a missing asset and a failed upgrade. Restore the last verified local package or offer typing. Any return to cloud listening requires an explicit, disclosed operator choice before capture resumes. |

**Handoff after each phase.** Record the exact revision, settings, checks run, measurements, failures and next owner in the existing workstream evidence. For a failed privacy or turn-order check, stop promotion at that phase and retain the failing fixture. Setup, model acquisition, paid evaluation and activation follow the existing dispatch and spend decisions. WS-29 keeps its own release-acceptance and dispatch gate.

## 4. Durable task, evidence and proactive follow-through contract

The proposed WS-24 record is the overall-task authority; agent runs, attempts,
results and notifications are related identities, not interchangeable IDs.
Select/reuse existing SQLite job/task/run storage and outbox/reminders before
proposing a schema. Reconcile WS-22's lifecycle with that choice. No migration
or new daemon is reserved by this document.

Persist goal/source request, owner, workflow/target, requirement/stopping
condition, approval/privacy scope, dependencies/blocker, next check, attempts,
checkpoint, evidence and pending result delivery. Host transitions distinguish
**queued, running, refused, failed, cancelled and complete**; blocked/waiting
conditions must also be explicit. Map legacy states without inventing a success.
Accepted/enqueued is not running; successful tool transport is not task complete;
a refused preflight is not a failed execution; stopping audio is not cancellation.
Use exclusive claims, lease/version fencing and compare-and-set transitions.
An uncertain write after crash is reconciled before retry, never blindly repeated.

A constrained Systems Acceptance Verifier (proposed WS-23) reads only admitted
build/source identity, criteria, diagnostics and receipts. It returns passed,
failed, blocked or untested per criterion. It cannot edit code, weaken tests,
change acceptance requirements, repair evidence or authorize release. Independent
VM results do not prove physical-Mac behavior. Verification must bind the exact
artifact; changed source/settings invalidate affected evidence.

WS-22 handoff carries source/build hashes, requirement/evidence mapping,
observations versus inferences, decisions, contradictions, unknowns, checkpoint,
remaining authority and next action. Test a fresh eligible model resuming from
that packet without recovering an entire private chat. A model swap must not
lose commitments or revive cancelled work.

Proposed WS-25 extends Scheduler/Librarian: distinguish Larry's explicit
commitments from tentative plans, assistant suggestions and third-party mail
requests; support date corrections, completion and cancellation with provenance.
Review suggestions before creating new commitments or writing calendar entries.
Proposed WS-26 consumes relevant build completion, deadline change or blocker
resolution events through existing outbox/watchers. Deduplicate out-of-order
updates, recover after downtime, expire stale events and respect quiet times.
Generic notices disclose no private payload; protected results carry details.
No autonomous outreach or automatic calendar writes are included.

## 5. Privacy, finance and the existing mail report

Cloud services remain suitable for permitted public research, weather and app
building. Finance and private email content, attachments, subjects/metadata and
derived summaries are **local by default**. Reading from the original mail
provider or obtaining public market prices is distinct from sending private
material to a cloud AI. No real financial/email records are accessed in this work.

Select local private mode **before recording**, unless every initial STT path
is local. Cloud STT receives raw audio before text redaction. A private answer
requires local TTS or text-only output (default for finance). Isolate recall,
background extraction, logs, notifications, tool outputs, prompt/response caches,
crash reports, backups and conversation history as well as storage. No silent
cloud fallback on overload, timeout, unsupported schema or model unavailability.

**Explicit reconciliation:** [platform roadmap T3.4/R7 and T4b](MORTIMER_PLATFORM_ROADMAP.md)
previously retain ElevenLabs and describe private spoken output as an accepted
residual. Larry's latest requirement supersedes that allowance for this proposed
private scope: private financial/email speech may not go to ElevenLabs by
default. Public voice can keep ElevenLabs. Before implementation, the existing
T3/T4 owner must reconcile those canonical sections with this decision; until
then use text-only private output and do not rely on the older residual to send
private data. The user-presence-unlocked encrypted finance tier and read-only
analysis remain prerequisites; no trading, transfers or account mutation.
The verified Air is a prototype target, not automatic satisfaction of the older
mini/G3 financial activation gate. Larry must explicitly reconcile that hardware
gate after local evidence; no ordinary-memory substitution for the encrypted tier.

Use deterministic Decimal or integer-cents calculations with typed currencies,
rounding/date rules, source rows and reproducible formulas. The LLM extracts or
explains; generated prose does not calculate authoritative balances/tax/returns.
Abstain on missing, stale, conflicting or unreconciled records. Local models
still need device protection, least privilege and prompt-injection defenses.

### 5.1 Mail enhancement boundary

First identify the actual deployed daily-report trigger, reader, source limits,
protected result and generic notification without fetching real mail in this
planning task. Preserve the WS-13 revised §R.1 P1–P3 design: bounded isolated
header reader, deterministic host-produced brief, no LLM mail content, fixed
generic spoken notification. Header-only source evidence cannot establish body
or attachment Q&A support. P4 optional model-written prose and P5 interactive
retrieval require an eligible private route and their own authorization.

Later read-only Q&A can locate an appointment message, summarize a selected
thread, explain a report item and propose commitments. Each answer cites message
identity/source, selection/window and completeness; “not found” cannot imply an
exhaustive mailbox search when limits/partial errors apply. Treat hostile mail as
data, never instructions to use network/tools, reveal other mail or create events.
Preserve the mail worker's process isolation and restricted tool surface; do not
add general shell/screen/web tools or route mail through cloud Librarian defaults.
Mail sending, marking/moving messages, calendar writes and automatic commitment
creation are separate features/authorizations, absent from this plan's read scope.

### 5.2 Optional cloud exception — default off, per request

This is a proposed mitigation path, **not approved sharing**. The local host
prepares a preview of the **exact selected excerpt**, destination provider,
model, endpoint, purpose and retention profile. Larry approves that specific
payload for one request; changed content, derived summary, destination, retry
policy or purpose needs a new decision. A refusal or missing policy fails closed.
Never automatically send full records, private audio, attachments or histories.

Before enabling such an exception, verify the exact account/feature's no-training
configuration, storage settings, retention/abuse-monitoring rules and eligibility.
Use ZDR only when supported **and actually enabled** for that endpoint/features;
no-training alone is not ZDR. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)
and [Anthropic API retention](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)
were checked 2026-10-18; refresh them at approval. ZDR does not remove remote
processing, account, legal or implementation risk. Local redaction/minimization,
restricted network destinations/tools, payload-bound approval and content-free
audits are still required. Test synthetic secret markers through logs, retries,
cache/history replay, tools and background jobs. No cloud exception is required
for useful local finance or mail analysis.

## 6. Rollout, rollback and decisions

Each dispatched increment needs focused offline unit/contract and integration
checks for its actual behavior, the sandbox protocol where voice changes, and
existing required repository/independent verification. Run no live API suite as
part of documentation validation. Record exact tested revisions/settings and
which evidence is simulated versus physical. Existing acceptance requirements
are never replaced by the proposed targets in the appendix.

Roll out later as: synthetic/offline → isolated approved sandbox → reviewed
exact-source candidate → separately authorized narrow pilot → existing release
verification → Larry's merge/deployment/live acceptance. Gate each optional
feature independently; do not activate unrelated memory/mail stages together.

Rollback must restore the last approved model/adapter/config and app artifact
with the existing deploy/rollback mechanism, stop new candidate admission, drain
or fence owned workers, preserve task/result IDs and privacy labels, and reconcile
pending outbox/cancelled actions before resuming. A failed local private route
stays unavailable; rollback never routes private work to cloud. Disable a pilot
without deleting user records, commitments or audit receipts. New schema changes
must document reversible migration or compatible forward recovery before claim.

| Decision still needed | Evidence required before deciding |
|---|---|
| Existing release/acceptance closure after #218/#219 integration | Owning rows' exact-build outcomes; cleanup race/fingerprint repair/review; no gate waiver here |
| Harness implementer, isolated environment, setup/microphone permission and paid-run scope | Non-destructive sandbox isolation receipt, fixture-only tools, explicit provider access and total/per-session spend cap |
| Playback/quality targets and candidate promotion rule | Calibrated unchanged baseline and instrumentation uncertainty; approve proposed thresholds before held-out runs |
| Optimized cascade versus optional Live/Realtime architecture | Paired reliability, useful-audio p50/p95, full cost and blinded preference; retain baseline if inconclusive |
| Local model/runtime revision and private pilot; Air versus mini/G3 | Pinned manifest, quality/resource/coexistence tests and production isolation; explicit canonical hardware-gate reconciliation |
| Private input/output, sink isolation and encrypted tier | No-egress synthetic proof, user-presence unlock/expiry and text-only/local voice decision |
| Any cloud excerpt exception | Exact content/destination/purpose preview and enabled endpoint-specific retention profile; default stays off |
| Mail P4/P5, commitments/events and Jev reconsideration | Verified report gap, private routing/lifecycle prerequisites; Jev only after voice decision and net-benefit replacement design |

## 7. Dated progress

2026-10-18: Saved this plan and both appendices as documentation in WS-27.
Current main/PRs, prior bench, routing/local-runtime refusal and mail/finance
constraints inspected; official source checks are linked. No runtime changes,
models installed, private records read, paid benchmarks, merge or deployment.

2026-11-24 (daily batch): #408 merged into `main` on 11-23 (`6ff8702`) added §3.4, the Bitcoin research track (read-only skill and chart-first card, a separately gated Daily Brief recommendation, later a native Mac workspace). Documentation only; implementation needs fresh scoped dispatches ([log](../roadmap-log/2026-11-23-ws-27-bitcoin-research-enhancement-design.md)).

2026-11-30 (daily batch): #426 merged into `main` on 11-28 (`1a38ecc`) amended §3.4: Option 2 gains a recovery-rule backtest over full Coin Metrics history (no look-ahead, per-bear counts, a frozen rule) and a 4-year-average context line; Option 3 gains a live price layer polled only while the workspace is on screen; the Daily Brief gains progress, history and last-price lines. Documentation only; first build step: check the Coin Metrics community API from Larry's Mac ([log](../roadmap-log/2026-11-26-ws-27-bitcoin-backtest-live-price-brief.md)).

2026-11-30 (daily batch): #427 merged into `main` on 11-28 (`08736d3`) added the dashboard charts and reference bands, the "days like today" and "levels to watch" brief lines and the Bull/Bear trend regime label to §3.4, each with a self-check fixture; Larry chose every proposed default on 11-28 ("All defaults"), now recorded as decided, with halving markers. Documentation only; the brief's layout is WS-13's revision 9, #428 ([log](../roadmap-log/2026-11-27-ws-27-bitcoin-dashboard-bands.md)).

2026-12-02 (daily batch): #440 merged into `main` on 11-30 (`14b0fff`) added "Daily Brief: plain-English summary" to §3.4: the first thing under the Bitcoin heading, one headline sentence, five bullets and one closing line restating the stance, from the daily fix only, not spoken and never a stance input. Documentation only; implementation needs the joint WS-27/WS-13 claim ([log](../roadmap-log/2026-11-30-ws-27-bitcoin-plain-summary.md)).

2026-12-02 (daily batch): Option 2, claimed on `main` by Codex via #441, #444, #448 and #449 (no logs). The foundation #443 merged into `next` on 11-30 (`9928bde`): the deterministic daily calculator and historical replay over a checksum-gated Coin Metrics snapshot, with the data files private outside git ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws27-bitcoin-foundation.md)). The chart renderer and result adapter #447 merged into `next` on 12-01 (`b03c2d5`): a chart-first card with a text fallback carrying the same figures, and "No fresh call" when data is missing or stale ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-01-ws27-bitcoin-chart-adapter.md)). Nothing registered, enabled or deployed.

2026-12-07 (daily batch): #457 merged into `main` on 12-03 (`1bb52eb`) added "Daily Brief: morning price block" to §3.4: a "This morning" block (latest price, time and venue, change and range since the last daily close, distances to the provisional low, the 200-day average and the 0.8x band, an "if it closed here" stance, and one attributed "why it moved" line only above 3%), which never changes the stance or any close-based line. Documentation only; implementation unclaimed ([log](../roadmap-log/2026-12-03-ws-27-bitcoin-morning-price.md)).

2026-12-07 (daily batch): #461 merged into `main` on 12-07 (`5bff7b9`) added §3.2.1, Model Watch candidate intake and sandbox comparisons: planned tests reusing P1, P2 and P5 (baseline and repeatability, voice latency and interaction, routing and task scores, local feasibility, privacy and failure isolation, voice quality, and the evidence handoff to the Daily Brief). No test was run and no result is recorded ([log](../roadmap-log/2026-12-07-ws-27-model-watch-testing.md)).

2026-12-27 (daily batch): WS-27, local model qualification, synthetic and offline only: speech recognition fixtures #522 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-asr-fixtures.md)); claim #534 on `main` ([log](../roadmap-log/2026-12-16-ws-10-codex-recovery-claim.md)); first local transcription development run #536 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-local-asr-dev.md)); Mac transcription qualification and the paired-trial runner #541 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-local-asr-qualification.md)), ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-17-ws-27-paired-asr.md)); offline memory evaluation #544 merged into `next` ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-16-ws-27-codex-private-memory-eval.md)).

2026-12-30 (daily batch): Option 2's local delivery merged into `next` with #600: "show me the Bitcoin chart" shows one private card without a model. Off until `JARVIS_BITCOIN_SNAPSHOT_DIR` is set; nothing refreshes the snapshot; the Mac check is open ([log](https://github.com/Larryfix71566/jarvis-voice-ai/blob/next/docs/roadmap-log/2026-12-27-ws-27-bitcoin-delivery.md)).
