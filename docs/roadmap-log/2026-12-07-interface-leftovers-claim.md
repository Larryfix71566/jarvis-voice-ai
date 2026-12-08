---
date: 2026-12-07
system: claude
rows: [WS-17, WS-35, WS-37, WS-45]
prs: [466]
---
# 2026-12-07: claim for the Interface and visualization leftovers (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2).
- **Go-ahead:** Larry, in his Claude session on 2026-12-07 at 21:02 ET (2026-12-08 02:02 UTC): "finish work on roadmap item - Interface and visualization. use sub-agents if possible". Claude listed what was left and said it would stay inside WS-37 unless told to take the Codex-owned items; Larry answered at 21:13 ET (02:13 UTC): "you can take it all".
- **What this PR changes:** Owner and Where only, in four rows, under §0 rule 14. No Status, Remaining work, Next step or Updated line, no checklist box and no plan is edited (rule 16).
- **Read at:** `main` `5bff7b9`, `next` `7664618`. No open PRs on the repository when the claim was written.

## What is claimed, and the evidence that it is open

| Row | Item | Evidence it is open (on `next` at `7664618`) | Branch into `next` |
|---|---|---|---|
| WS-37 | VoiceOver cannot read a transcript row's time; tests the plan's §5.3 lists that were never written; three small cleanups | `Console/ConversationThreadView.swift:711-712` has a label and no value, hint or custom content; Phase 3 log, "VoiceOver does not get the time; open" | `claude/ws37-interface-leftovers-20261207` |
| WS-17 | The roadmap result would open the plain composed list, without provenance, Refresh or filters, if the composer attached a layout to it. **Corrected 2026-12-08 after measuring: this is latent, not live.** | `Display/WorkspaceResultPane.swift:149` uses `RoadmapView` only when `payload.layout == nil`, and `jarvis/bot/compose_templates.py:149-155` builds a `roadmap` block. But running the real composer on `next` at `7664618` against its own `ROADMAP.md` gives `compose_fallback tool=repo_read_file reason=no_content` and a payload with no layout: the expanded snapshot is 746,822 bytes, it is carried twice when composed, and that exceeds the 1,200 KiB display ceiling (`jarvis/bot/compose_schema.py`), so the composer falls back and `RoadmapView` is used. A roadmap whose expanded snapshot is under about 614 KB (for example after an archive) would take the plain-list path. `main` has no composer. No test builds a roadmap payload with a layout. Nothing seen on a running build. | `claude/ws17-roadmap-composed-view-20261207` (no change pushed) |
| WS-35 | C10 instructions §4 does not state the same-session rule | `docs/acceptance/ws35-c10-freeze-performance-baseline.md:57` still reads "≤1.10× the crystal baseline"; the replacement text is in `docs/roadmap-log/2026-11-12-ws-36-c6-same-session-comparison-decision.md` | `claude/ws35-interface-leftovers-20261207` |
| WS-35 | `shared/MortimerOrbRendering`'s own tests are not run by CI | `.github/workflows/validate.yml` `swift-tests` matrix lists JarvisKit, MortimerHost and MortimerPhoneCore only | same |
| WS-35 | Hosted `WindowVisibilityTests.testActualWindowHideShowAndDetachUpdateVisibility` timing failure | Failed on the `next` push of `e3317a0` (run 47127337310, job 144327266906, line 85: "must settle visibly within the original three-second bound"); passed on `c5c81df` and `7664618` | same |
| WS-45 | Two Phase 1 log files have no front matter, so `scripts/check_roadmap.py` fails and the `allowlist` job is red on every `next` push since 12-01 | Run 47966578751, job 147141799561: `2026-12-01-ws-45-phase1-diagnostics.md: no front matter`, `2026-12-01-ws-45-stdio-adapter.md: no front matter` | `claude/ws45-log-front-matter-20261207` |

## Not claimed

Every Mac check stays with Larry: the 19 unticked boxes in `docs/acceptance/mac-acceptance-2026-11-11.md` §4, the WS-21 external-monitor boxes, the plan's §4.5, §5.4 and §6.4 checks, the frame-time probes that are skipped on GitHub, C10's route choice, the follow-glow decision and §6.1's visual tuning. C9's simulator run needs a Mac.

- **Next actor:** Larry: merge this claim. Claude: the four PRs into `next`, each with its own log file.
