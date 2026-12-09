---
date: 2026-12-09
system: codex
rows: [WS-39]
prs: [499]
---

Larry approved an explicitly selected, isolated personality trial after the normal startup test in #499. CX-35 registers the implementation branch on main. The trial must pass all of the following before it can supply live evidence:

- Enter through the voice session startup path. Render the real personality prompt for the selected model, with fixture identity and synthetic history only.
- Prove zero reads of personal memory, pending notices, or previous conversations, and zero writes of trial content to normal history. Confirm a seeded private canary does not reach the recording client.
- Prove an ordinary synthetic greeting reaches the recording client exactly once. Protected or unknown input remains refused. Real tool requests cannot execute, including through delegation or fallback.
- Preserve refusal on ordinary memory-bearing sessions, and prove an ordinary session opened after a trial cannot inherit its permissions or history.
- Verify the deployed revision, actual model and local voice before collecting live answers and Larry’s listening judgments. An isolated trial cannot establish ordinary-session availability or acceptance of real tool actions.
