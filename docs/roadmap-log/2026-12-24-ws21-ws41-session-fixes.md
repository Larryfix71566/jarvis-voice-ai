---
date: 2026-12-24
system: claude
rows: [WS-21, WS-41, WS-17, WS-40, WS-44]
prs: [585]
---

# Fixes from Larry's session on installed `3b160faf`

## Session evidence (12:20 to 12:29 EST)

- Weather opened on the C34H89x by itself, came back with `display_return`, and went out again with `display_show`. The app confirmed each move. Larry was asked to confirm by eye; he reported the empty panel below and nothing against the moves.
- Connected time: 544.7 s. The running total reached 735 s against 300 s authorized. The Mac showed warnings at 4:00, 4:40 and 5:00; nothing disconnects automatically.
- Not covered: pointer transfer, unplugging during a transfer, a request while unplugged.

## What Larry asked for

- **Empty panel** ("we still see an empty window in the main screen"). Results on the other display leave the main window's results area. When none are left there, the conversation gets the space and one line names what is away, with **Bring back**. The same applies to Skills, the memory graph and workflows.
- **Newer models** ("a daily model feature check that should update what Mortimer knows as active and available"). The check found and tested `claude-opus-5-6` on 12-22. Proposals are off in production, and a proposal only replaces a pin. Now every Claude model that passes is written to `data/status/available_models.json` and can be chosen by voice after the voice receipt check, which the daily job runs. The notice says "You can now use Opus 5.6". Workload pins and council members do not change.
  - `claude-sonnet-5-6` was never tested: Codex CLI updates retested Claude models and used up the daily limit. A test now repeats only when its own CLI changes, and one test covers every pin a model could replace.
  - Checked live on the pinned 2.1.291: Opus 5.6 and Sonnet 5.6 answer and pass the voice receipt proof. `claude-fable-5-5` does not: "It may not exist or you may not have access to it."
- **Orb ring** ("I dont remenber what the colors are"). A key sits under the model name, with a tooltip on the orb.

## Found in the logs

- **Specialists died at the seventh round.** `strictest()` joined source labels without removing repeats, so the label more than doubled each round and passed its 4,096 character limit. Three of four developer runs failed with ValueError. Repeats are now dropped; the level rules are unchanged.
- **A lost answer at 12:25:49.** A background result was rewritten in the context while Mortimer waited for his own tool call, so the turn was refused. The rewrite now waits for the turn to end.
- **Not fixed: a lost answer at 12:28:13.** Opus 5.5 called `delegate_task` without its gateway prefix, and the gate refused the turn. The gate is a safety check, so changing it needs its own review.

## Next actor

larry: merge, then the release. After it, run the daily check once so Opus 5.6 is offered without waiting for 06:30.
