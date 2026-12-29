---
date: 2026-12-29
system: claude
rows: [WS-01]
prs: []
---

# Private words are masked on the Mac, and unsure turns wait for Larry

CX-50, claimed in #615. Not installed; no setting on the Mac was changed.

## What changed

- `jarvis/private_words.py` (new) decides one finished turn: mask a clear match and send the rest, hold the turn when unsure, or send it unchanged. Only patterns on this Mac decide.
- A held turn is answered with "send as is", "mask it" or "don't send". A plain "yes" does not send it, because another question may be waiting. Any other turn discards it.
- Digits shaped like an account number (7 to 19, written or spoken) are masked with nothing beside them. A label in Larry's own words releases that one number. A valid card number is asked about even when labelled, and a label such as PIN, login or member does not count.
- A masked value is remembered in memory for the session, so a later repeat is masked. Nothing about it is written to disk.
- `execute_chat` masks every outgoing message as the last step, which covers voice, specialists, planning, the council, the Edit tab and background maintenance. The direct completion calls in the specialist, supervisor, planner and council paths do the same.
- With on-device hearing, a turn holding a private word now reaches the turn handler on this Mac so it can be masked; before, it was refused earlier.
- A turn with an account number is no longer refused whole. Questions about balances, deposits and pay still are (CX-43, CX-47).
- `JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED` is now on unless set to false. `JARVIS_SENSITIVE_GUARD_ENABLED=false` still turns everything off.

## Measured with invented data

Four rounds of new wording were each written before their misses were fixed. The first-try figures are the honest ones.

| Round | Private sentences sent without masking or asking, first try | After fixes |
|---|---|---|
| 1 | 12 of 32 | 0 |
| 2 | 12 of 30 | 0 |
| 3 | 7 of 20 | 3 |
| 4 | 5 of 20 | 4 |

Ordinary text, first try: of 125 sentences with phone, order, date, size and similar numbers or talk about passwords, 8 had a number masked and 2 raised a question. Now 5 and 2. The kinds still masked are unlabelled spoken phone numbers, meter and odometer readings, and long numbers in arithmetic.

## Limits

- A secret with no hint around it is sent, for example "the hbo one is Falcon22". The known misses are listed in `tests/unit/test_private_words.py`.
- Results that are source files or build output are not masked, because the placeholder would be written back into the file. Secret files are already refused by those tools.
- Pictures and attached documents are not checked, and neither are the direct fallback calls of the background memory jobs, which are used only when model routing is off.
- With Deepgram hearing, the sound itself has already left the Mac before any of this runs. Apple hearing closes that.
- Specialists cannot ask Larry in the middle of a task, so an unsure value there is masked.

## Left

larry: merge. Then a check on the Mac with invented words, as part of a build Larry chooses to install.
