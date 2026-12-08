---
date: 2026-12-07
system: claude
rows: [WS-35, WS-34]
prs: [469]
---
# 2026-12-07: WS-35 leftovers: C10 wording, orb package in CI, box 549 (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2).
- **Go-ahead:** Larry, 2026-12-08 02:13 UTC: "you can take it all". Claim: #466 on `main`.
- **Change:**
  - **C10 instructions, section 4.** `docs/acceptance/ws35-c10-freeze-performance-baseline.md`: "≤1.10× the crystal baseline" becomes "≤1.10× the median of five crystal runs measured back to back in the same session as five arcs runs (Larry, 2026-11-12)". The text is the replacement the 11-12 decision log gave Codex as a follow-up ([log](2026-11-12-ws-36-c6-same-session-comparison-decision.md)); `ORB_SPEC.md` Measure first and `OrbShellFrameTimeTests.testC6ArcsAndRefractionAgainstSameSessionCrystal` already use that method.
  - **The shared orb package gets a CI job.** `.github/workflows/validate.yml`: `shared/MortimerOrbRendering` joins the `swift-tests` matrix. C9 (#411) moved the orb renderer there with its own `SyntheticOrbTests`; MortimerHost's job builds the package but runs only MortimerHost's test targets, so those three tests ran nowhere.
  - **Box 549 (WS-34's C8 nit, assigned to `claude` in that row's Next step).** `docs/acceptance/mac-acceptance-2026-11-11.md`: the source checklist's box 549 now carries the wording `ROADMAP.md` already has (the carousel is on the main screen; the second screen keeps its grid, decision 4).
- **Evidence:** the workflow parses and its matrix reads `macos/JarvisKit, macos/MortimerHost, ios/MortimerPhoneCore, shared/MortimerOrbRendering`. Whether the new job compiles and passes is this PR's own CI run; the package has never been tested by CI before.
- **Left:**
  - The hosted `WindowVisibilityTests.testActualWindowHideShowAndDetachUpdateVisibility` timing failure (failed on the `next` push of `e3317a0`, passed on `c5c81df` and `7664618`). A helper was reading the hosted logs when the session reached its usage limit; no cause is established and no change is in this PR.
  - C10's title and sections 1 to 3 still speak of the freeze build; retargeting them waits on Larry's route choice.
  - C9's simulator run, C10's measurements and the frame-time probes need the Mac.
- **Next actor:** Larry: merge. Claude: the `WindowVisibilityTests` diagnosis.
