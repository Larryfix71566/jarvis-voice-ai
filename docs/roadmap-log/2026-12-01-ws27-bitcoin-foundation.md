---
date: 2026-12-01
system: codex
rows: [WS-27]
prs: [443]
---
# WS-27 Option 2: Bitcoin daily calculator and replay

- Claim: #441, foundation only. The deterministic calculator implements strict daily recovery, provisional lows, 200-day trend regime, and 4-year context, and supplies a checksum-gated snapshot and historical replay with distinct immature outcomes. No registrations, app screens, guidance on holdings, model calls, ticker, or deployment.
- Source: on Larry's Mac the public Coin Metrics API returned BTC daily PriceUSD. A byte-pinned archive and API response matched exactly on all four overlapping dates. Joined: 5,980 consecutive labels (2010-07-18 through 2026-11-30), with UTC fixes one day later. Manifest, acquisition timestamp, source URLs and checksums are in `jarvis/bitcoin/reference_manifest.json`; the actual files and generated report are private outside git. The one-time Bitstamp check matched six calendar labels within 0.1542% and supplied no rows to the snapshot.
- Evidence: 11 focused tests, Ruff F checks and roadmap check passed. The offline report completed on the private Mac snapshot. The 2026-11-23 UTC frozen fix reproduced the published stance, close, 200-day average, prior 84-day high and provisional low to the stated precision. The replay found seven completed bears and one still open. Seven bears had a qualifying firing; six of their first signals had 180 days of follow-up and one of those six finished lower. Counts are descriptive, not odds.
- Terms: [Coin Metrics archive license](https://github.com/coinmetrics/data#license) is CC BY-NC 4.0. Reviewed [Kraken terms](https://www.kraken.com/legal/global-terms) and [Coinbase market-data terms](https://www.coinbase.com/legal/market_data) for the claim preflight; neither venue is approved for export, downstream display or use in this change. Recheck terms for the chosen feed and audience before any ticker implementation.
- Next: Larry merges this foundation if ready. The Option 2 skill/card and authenticated asset path need the next scoped claim and a Mac check; the WS-13 Brief and native workspace are not wired. The private replay is not a current recommendation.
