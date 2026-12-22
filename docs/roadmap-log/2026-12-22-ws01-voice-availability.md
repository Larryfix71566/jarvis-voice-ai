---
date: 2026-12-22
system: claude
rows: [WS-01, WS-40, WS-44]
prs: [565]
---

# Mortimer answers ordinary requests again; the voice model can be chosen by voice

Larry reported on 2026-12-22 that Mortimer "can't process any of my requests".

## Cause

Read from production's `logs/bot.launchd.log` at `5a10af1`:

- #502 lets only greetings, small arithmetic, the roadmap and four named topics reach the model. Every other turn got the fixed private reply: 19 times on 12-16 and 3 times on 12-22. The 11-30 session, before the rule, has none.
- Private turns were meant to stay on the Mac, but `make_route_client` has no local runtime ("local model runtime is not configured").
- One unclassified message raises the session's floor to confidential. Since #495 the Claude route refuses that level, so a turn that did match the phrase list was refused as well (14:47:03).

## Larry's decision

2026-12-22 14:55 EST: "Right now only personal financial questions should be kept local. Meaning anything related to account numbers or the like". 14:56 EST: "I should also be able to select the current model for Mortimer by voice. I need to be able to see the current model under the orb".

For model dispatch this supersedes the broader local-only wording of 2026-12-06 and CX-33/CX-36, and restores his 2026-11-24 rule.

## What changed

- **Route.** The Claude subscription again carries every privacy level. Codex, Kimi, SAYGM and direct APIs are not widened.
- **Turns.** A spoken or typed turn is sent unless it holds or asks about his account details: card, account, routing, IBAN and Social Security numbers, credential literals, balances and similar questions about his own accounts. Those turns are refused with a sentence that says why, and leave nothing in the session.
- **Tool results and memory.** Account numbers and credential literals are blanked before the model reads them.
- **Prompt.** His name, timezone, units and remembered facts are back.
- **Voice model.** "Switch to Opus" is read by host code from his own finished turn, before any model sees it. It checks the capability receipt, saves the choice, then moves the live session. No receipt means no switch. `model_route` still cannot change anything, and the voice tool menu is unchanged, so the current receipt stays valid.
- **Receipts.** `verify_claude_tool_receipts.py --voice-models` proves the current voice menu for each model that can be chosen.
- **Orb.** `voice/routes` carries a short model name, shown under the orb while connected.
- **Trial and gate.** The personality trial keeps its own strict check. The hearing loopback's private phrase is now an account question.

## Not covered

- With cloud hearing on, Deepgram receives the audio before there is text to check, account numbers included. Only `JARVIS_STT_PROVIDER=local` changes that.
- Detection is pattern matching and can miss unusual wording. A money amount inside a tool result, such as a balance in an email, is not blanked; account numbers are.
- Swift was compiled and tested only by hosted CI, not on the Mac.
- Nothing has run on the Mac yet.

## Next actor

- larry: merge, deploy, then ask an ordinary question, say "switch to Opus", and check the name under the orb.
