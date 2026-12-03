---
date: 2026-12-02
system: codex
rows: [WS-44]
prs: [456]
---
# WS-44: opt-in Full Isolation in the local speech service

- **Change:** Selected higher/clearer British voice processing is opt-in in an
  existing designed-voice manifest. It uses the pinned local DPDFNet8 HR
  model, continuous macOS Core Audio +100-cent pitch, and the selected tone
  filters without added echo. Queue, DSP and native buffer size are bounded.
  Early inability to produce audio uses the existing Daniel fallback; a
  disconnected request discards its pending effect tail.
- **Evidence:** Apple silicon Mac, local assets only, test port allocated by
  the OS. Using the actual pipecat client and local Qwen/Kokoro service
  engines, first returned PCM was 1009 ms after warm-up on the first request
  and 415/412 ms on the next two. Maximum inter-chunk arrival gaps were
  284/283/280 ms. PCM counts were 52800/60480/62400 at 24 kHz. Cancel after
  first client frame stopped the worker in 177 ms; the next designed request
  produced fresh PCM. The unavailable designed voice returned 503 and real
  Daniel returned 200 on the existing retry. Against the chosen preview,
  aligned 10 ms RMS envelope correlations on three fixture lines were
  .9925/.9951/.9848; that measures similarity, not audible equivalence.
  49 focused Python tests passed; Ruff F, syntax, Swift compile and diff
  checks passed locally.
- **Not changed:** deployed voice, harness, listener port, bot, apps, and
  launch settings. No private sample, transcript, model or audio in git.
  PCM timings are not acoustic latency and aren't an acceptance result.
- **CI context:** the required merge of main is inherited history only; it
  adds no authored changes outside WS-44 other than this log. The merged
  starting point already failed the roadmap checker for two WS-45 logs from
  next without headers (phase1 diagnostics and stdio adapter). Not changed
  by this branch.
- **Next:** Codex: report CI for this draft. Larry: listen through the real
  app and decide on activation only after reviewing latency and interruption.
