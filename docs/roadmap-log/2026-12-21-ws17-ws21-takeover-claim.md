---
date: 2026-12-21
system: claude
rows: [WS-17, WS-21, WS-44]
prs: []
---

# Release verification and display acceptance move from Codex to Claude

Larry asked Claude to take over Codex's Mortimer deployment and external-monitor acceptance work. This claim covers two release verification repairs (WS-17) and the installed display acceptance run (WS-21). It changes documentation only.

## Checked today, read-only

| Handoff statement | Result |
|---|---|
| Installed `20430c6a`, target `972826ab`, main `ed55f7c9` | Confirmed from the production Git HEAD, the app plist and GitHub. |
| JarvisKit: 278 tests, no failures, 1 skipped | Confirmed in `deploy-jarviskit-20261221-202251.txt`. The skip is `testSyntheticHearingLoopback`. |
| Hearing assets still present | Confirmed. All 12 files match `services/mortimer-hearing/nano.json`. They are under `/private/tmp`, so they may not persist. |
| Empty Deepgram key stops the supervisor fixture | Reproduced offline on `972826ab`. `Settings` raises a validation error. With `JARVIS_STT_PROVIDER=local` it constructs without a key or model directory. |
| 48 conflicts between `main` and `next` | Reproduced. Every conflicting file was changed by #553. |

## Not in the handoff

An earlier deployment of `788e1cd` stopped at 17:46 EST in the supervisor group, after every other group passed. The cause was not the Deepgram key, because that validator arrived later with #546. All three tests failed with `Claude native tool version has no verified contract`.

The verified versions are 2.1.290 and 2.1.291. The package in production's configured CLI directory, `~/.mortimer/claude-cli`, is 2.1.291. The run was probably given another CLI. Its log does not record the path, so this is not proven. The next run needs `JARVIS_CLAUDE_SUBSCRIPTION_COMMAND` set to the configured CLI. No version needs to be added.

`scripts/deploy_main.sh` deploys `origin/main` only. The two runs today logged `next` as the target, so they used a changed copy that is not in the repository. The copy has to be reviewed against the repaired script before the next deployment.

## Next actors

- larry: merge this claim. Merging also approves the CX-42 exception to §0 rule 8.
- claude: then open the repair PR into `next`. The complete JarvisKit suite runs with the real hearing loopback, and a missing or skipped case still stops the release. The supervisor fixture selects local hearing for its synthetic settings only.
- larry: merge the repair. Deployment and the live WS-21 checks follow.

No code, production file, setting, model or service was changed. No Deepgram time or paid call was used.
