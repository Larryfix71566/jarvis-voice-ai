# WS-27 Bitcoin research foundation

This is an offline calculator and one private chart card. It consumes
one private BTC/USD daily snapshot; it does not fetch prices, consult an account,
or make trading recommendations.

`delivery.py` shows the card when Larry says or types "show me the Bitcoin
chart". It is off unless `JARVIS_BITCOIN_SNAPSHOT_DIR` names an absolute local
folder holding `snapshot.csv` and `manifest.json`, checked against each other on
every request. The bot and the admin sidecar both read that setting. The host
answers the request itself, so no model sees it, the prices or the card. A
snapshot whose last fix is before the latest UTC midnight shows "No fresh call".
Replace both files together to refresh it.

The reference manifest describes the privately pinned Coin Metrics Community
archive and the complete API tail response. The dates in those inputs are
provider labels; a label's fix is the following UTC midnight. Raw data and
generated reports are not repository content. See the [Coin Metrics archive
license](https://github.com/coinmetrics/data#license) and keep the snapshot
within approved noncommercial/private use. Kraken and Coinbase are only
planned, separately gated ticker sources; neither feeds this calculator.

To reproduce the snapshot, fetch the two exact sources listed in the manifest
to private local storage. Check their SHA-256 hashes against the manifest
before passing their bytes to `jarvis.bitcoin.snapshot.join_sources`. If a
fresh API response has changed, it is a new acquisition and requires its own
manifest rather than replacing the pinned bytes. The private report entry point
from the project's Python environment is:

```sh
python -m jarvis.bitcoin /private/path/snapshot.csv jarvis/bitcoin/reference_manifest.json
```

The report keeps completed 180-day outcomes separate from immature signals
and does not infer probabilities. A firing is a false-to-true transition of
the daily recovery rule. For this method version, a reversal is a subsequent
strict close below the 200-day average or a break of the provisional low; an
equal close at the provisional low is a retest. A fresh all-time closing high
ends a bear; on its day a new firing is classified as outside the bear.
The retrospective floor is never used for a signal. Data gaps reset rolling
windows and prevent reports from claiming complete historical coverage.
Returns and drawdowns are fractions, not percentage points.
