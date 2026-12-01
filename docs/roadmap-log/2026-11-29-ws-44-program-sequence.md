---
date: 2026-11-29
system: claude
rows: [WS-44]
prs: []
---
# WS-44: one program sequence for all open work, led by voice latency and local speech

- **Change:** Documentation only.
  - `docs/plans/MORTIMER_RELEASE_CLOSURE_PLAN.md` gains §10, "Program sequence from 2026-11-29". It sets out:
    - the day-1 items A to F;
    - one Mac sitting;
    - the ordered work after day 1;
    - local speech as its own process;
    - what it supersedes;
    - open decisions;
    - what is untested.
  - ROADMAP.md gains:
    - row WS-44, "Voice latency and local speech";
    - the §3 reservations: port `7863`, launchd label `com.mortimer.speech`, `JARVIS_TTS_PROVIDER`, `JARVIS_LOCAL_TTS_VOICE` and `JARVIS_VAD_STOP_SECS`;
    - §4 entry CX-30, for the files WS-44 shares with WS-40.
  - Dated notes in `MORTIMER_PLATFORM_ROADMAP.md` (R7, T3.4) and `MORTIMER_LOCAL_VOICE_AND_MINI_PLAN.md` point to §10.
- **Approval:** Larry, Claude Duet channel, 2026-11-29 21:49:16 UTC: "Yes to both". He was approving the plan in the closure plan with a new WS-44 row, and Kokoro as its own speech process. His direction: 17:45:56, 17:47:51 and 17:49:23 UTC, quoted in §10.1.
- **Evidence:** the plan was drafted by Claude Fable 5.2 and checked against `next` `228f850` by Claude Opus 5.5. Lock pins, CLI pin, the hand-off branch, the WS-43 reservations, D-010 and the absence of `JARVIS_TTS_PROVIDER` and `JARVIS_VAD_STOP_SECS` were confirmed in the repo. Kokoro was timed in a cloud container only. `python3 scripts/check_roadmap.py`: 0 errors. It gives two advisory warnings because WS-40 and WS-42 are defined on `next` only.
- **Not done here:** no code; no Mac step; no row status for WS-39 to WS-43 (their lag is left for the daily batch).
- **Next:** claude: items F and E as PRs into `next`, and the item B and item D paste blocks. larry: the day-1 sitting (§10.3).
