---
date: 2026-12-22
system: claude
rows: [WS-44]
prs: []
---

# WS-44 claim: tune the local voice with sliders

Larry, 2026-12-22, in his Claude session: "I want to add sliders that adjust the relevant parts of Mortimer's local voice so I can tune it."

- **Change (docs only):** the branch and files on WS-44, CX-45, and the §3 reservation: routes under `/tune` on the existing port 7863 and the runtime file `services/mortimer-speech/models/tuning.json`. No environment variable, port or launchd label.
- **Codex's slice:** WS-44 gave Codex the Full Isolation service files. Larry's request names their hard-coded values, so tuning cannot avoid them. #456 and #458 are merged, no pull request was open on 2026-12-22, and Codex's Full Isolation branches have no commits missing from `next`.
- **Evidence:** `python3 scripts/check_roadmap.py`: 0 errors, 0 warnings.
- No status or acceptance change.

## Next actor

- larry: merge this before the code PR.
- claude: open the code PR into `next`.
