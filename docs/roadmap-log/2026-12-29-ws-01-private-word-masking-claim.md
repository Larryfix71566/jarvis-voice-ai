---
date: 2026-12-29
system: claude
rows: [WS-01]
prs: []
---

# WS-01 claim: mask private words, and ask Larry when unsure

Documentation only: WS-01's Where and Scope, CX-50, and the privacy rule in §5.1.

Larry, 2026-12-29:

- "we dont want any account or login and password info going out of the local environment so let's be sure we have something in place, local, to make the decision on the info"
- "let's roll with the masking, with my approval when unsure"
- "included anything that looks like an account number as well"
- "if I specifically identify a number as something other than an account number then it would ok to send"

## The rule

| What the local check finds | What happens |
|---|---|
| A clear password, login or number shaped like an account number | It is masked on the Mac. The rest of the message goes. |
| Something it is unsure about | The message is held. It goes only if Larry approves. |
| A number Larry himself names as something else, such as an order number | That number goes. |
| A number that passes the card check, whatever Larry calls it | Masked, and Larry is asked. |
| A question about his own balance, deposits or pay | Unchanged: stays local (CX-43, CX-47). |

The label must be in Larry's own words. Text inside a note, email or web page cannot release a number, and a label such as PIN or login does not count. These edges are Claude's reading of Larry's words, told to Larry the same day.

The existing setting `JARVIS_SPOKEN_CREDENTIAL_GUARD_ENABLED` changes from off to on by default; no new setting is reserved.

## Limits

The check is a set of patterns, so it can only ask about wording it recognises as suspicious. An earlier rough version sent 3 of 10 oddly worded invented secrets without asking. The code PR must report the figure for the real one, and how often ordinary numbers are masked by mistake.

Left: larry merges this claim, then Claude opens the code PR into `next`. Nothing is installed or switched on.
