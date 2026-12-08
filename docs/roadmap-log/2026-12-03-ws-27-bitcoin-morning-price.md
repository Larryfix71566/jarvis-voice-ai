---
date: 2026-12-03
system: claude
rows: [WS-27, WS-13]
prs: [457]
---
# WS-27: a morning price block in the brief's Bitcoin section

- **Change:** Documentation only. Plan §3.4 gains "Daily Brief: morning price
  block": a "This morning" block with the latest price, its time, venue and
  change since the last daily close; the low and high since that close; where
  the price sits against the provisional low, the 200-day average and the
  0.8x band; an "if it closed here" provisional stance; and, only when the
  move exceeds 3%, one attributed "why it moved" line from the existing
  mcp-web `web_search` tool. Above 3% either way the block goes first in the
  Bitcoin section and the plain-English summary's headline and closing line
  lead with the move and say it counts only at a daily close; otherwise it
  replaces the 2026-11-26 last price line after the detail lines. The
  summary's first bullet is renamed "Last close". Hard rule: the morning
  price never changes the stance, its history, stored closes or any other
  close-based line. Data stays on the venues the live price layer already
  names (Kraken Ticker, Coinbase Exchange fallback, 5-second timeout), with a
  "Morning price unavailable" line when neither answers. Worked example,
  self-check fixture and exit check included. The mail, calendar and brief
  plan §R.0g's Bitcoin clause names the block in place of the labelled last
  price.
- **Evidence:** Larry's messages in his Claude Duet channel on 2026-12-03
  (14:09:40 and 14:12:40 UTC), quoted in the section. The 2026-12-03
  overnight figures came from news write-ups read in the channel and were
  not reproduced in this PR. The worked example's distances were computed
  from the frozen 2026-11-23 figures; its morning price, range and cause are
  invented for the example.
- **Left / next actor:** larry: merge. Implementation stays unclaimed and
  needs the joint WS-27/WS-13 claim for the brief's Bitcoin section already
  noted on both rows. The row's text is left for the daily batch.
