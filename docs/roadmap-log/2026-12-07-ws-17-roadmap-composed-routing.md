---
date: 2026-12-07
system: claude
rows: [WS-17]
prs: [472]
---
# 2026-12-07: WS-17 roadmap result keeps its interactive view under a composed layout (Claude)

- **System:** Claude (Claude Code cloud session, Fable 5.2). The defect was traced and measured by a helper; the change and tests were written and read by the main thread.
- **Go-ahead:** Larry, 2026-12-08 02:13 UTC: "you can take it all"; 02:53 UTC: "continue closing items". Claim: #466 on `main`.
- **What was wrong, and how live it is.** The result pane used the interactive `RoadmapView` (provenance, Refresh, filters, counts) only when the payload had no `layout`. The composer attaches a layout whenever it can, and for a roadmap that layout is a header plus one roadmap block, which the pane then drew as a plain list of disclosure groups. **This is latent, not live:** the real `ROADMAP.md` expands to a 746,822-byte snapshot, the composer would carry it twice, and that exceeds the 1,200 KiB display ceiling, so the composer logs `compose_fallback tool=repo_read_file reason=no_content` and sends no layout (measured by running the real composer against `next` at `7664618`). A roadmap whose snapshot is under about 614 KB, for example after an archive, would have lost the interactive view with no code change. `main` has no composer.
- **Change (`macos/MortimerHost/Sources/MortimerHost/Display/`):**
  - `WorkspaceResultPane.swift`: one predicate, `DisplayPayload.isInteractiveRoadmap` (a roadmap, not protected-local, and either no layout or a layout holding only header and roadmap blocks), and `composedLayoutForPane` (nil for an interactive roadmap). The pane's five layout checks (headline, mode picker twice, the summary/sources switch, the view chooser) read those, so a roadmap with the composer's roadmap-only layout is presented exactly as the same roadmap without one. A layout with any other content block keeps the composed renderer. Protected-local behaviour is unchanged.
  - `DisplayContentView.swift`: comment only. Its `.roadmap` case stays, for surfaces with no workspace result and for a roadmap block inside a larger answer.
- **Tests (new):**
  - `macos/MortimerHost/Tests/MortimerHostTests/RoadmapComposedRoutingTests.swift` (5): no layout; the composer's roadmap-only layout (asserting the fixture really decodes with its layout); a layout with another content block; a composed answer that is not a roadmap; a protected-local roadmap. The envelope is the shape the real composer printed for a small roadmap.
  - `tests/unit/test_roadmap_composed_payload.py` (2): a small roadmap composes to `["header", "roadmap"]` with the legacy `roadmap` field kept; a roadmap too large to carry twice falls back with an answer identity and no layout. Run locally with `--noconftest` (the session has no `openai` or `pipecat`): 2 passed, with `test_compose_templates.py` 24 passed.
- **Not tested here:** no Swift toolchain in the session; CI's Swift jobs are the first compile. No rendered test of the pane itself. Nothing seen on a running build.
- **Left:** a test that combines a roadmap filter with a supporting-display transfer (none exists). The Larry boxes for the roadmap view on the Mac.
- **Next actor:** Larry: merge.
