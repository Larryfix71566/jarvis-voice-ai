"""Validate a private, provenance-bearing snapshot before calculating with it."""

import csv
import hashlib
import io
import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .daily import METHOD, Close


def _utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
        raise ValueError("expected an explicit UTC timestamp")
    return stamp


def _day(value):
    label = date.fromisoformat(value)
    if label.isoformat() != value:
        raise ValueError("expected YYYY-MM-DD provider date")
    return label


def load(snapshot: Path, manifest: Path) -> tuple[Close, ...]:
    """Read validated daily closes from a private snapshot."""
    closes, _ = load_verified(snapshot, manifest)
    return closes


def load_verified(snapshot: Path, manifest: Path):
    """Return the rows and the exact metadata checked against them."""
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    raw = snapshot.read_bytes()
    if hashlib.sha256(raw).hexdigest() != metadata.get("sha256"):
        raise ValueError("snapshot checksum mismatch")
    if metadata.get("method") != METHOD or metadata.get("metric") != "PriceUSD":
        raise ValueError("unsupported snapshot method or metric")
    if metadata.get("fixing") != "following-utc-midnight":
        raise ValueError("unsupported fixing convention")
    for key in ("provider", "license", "asset", "sources"):
        if not metadata.get(key):
            raise ValueError(f"manifest missing {key}")
    if metadata["asset"] != "btc":
        raise ValueError("snapshot is not BTC")
    acquired = _utc(metadata["acquired_utc"])
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
    if reader.fieldnames != ["label", "usd"]:
        raise ValueError("expected label,usd header")
    closes = []
    for row in reader:
        if set(row) != {"label", "usd"} or None in row.values():
            raise ValueError("invalid snapshot row")
        item = Close(_day(row["label"]), Decimal(row["usd"]))
        if closes and item.label <= closes[-1].label:
            raise ValueError("snapshot dates are not unique and increasing")
        if item.fix > acquired:
            raise ValueError("snapshot includes an acquired-before-fix row")
        closes.append(item)
    if (
        not closes or metadata.get("rows") != len(closes)
        or metadata.get("first_label") != closes[0].label.isoformat()
        or metadata.get("last_label") != closes[-1].label.isoformat()
    ):
        raise ValueError("snapshot coverage differs from manifest")
    return tuple(closes), metadata


def join_sources(archive: bytes, tail: bytes) -> bytes:
    """Join Coin Metrics archive and a complete API response, never another metric."""
    history = {}
    reader = csv.DictReader(io.StringIO(archive.decode("utf-8"), newline=""))
    if not {"time", "PriceUSD"} <= set(reader.fieldnames or ()):
        raise ValueError("Coin Metrics archive missing time or PriceUSD")
    for row in reader:
        if row["PriceUSD"]:
            c = Close(_day(row["time"]), Decimal(row["PriceUSD"]))
            if c.label in history:
                raise ValueError("duplicate archive date")
            history[c.label] = c.usd
    api = json.loads(tail)
    if api.get("next_page_token") or api.get("next_page_url"):
        raise ValueError("API tail must include all requested pages")
    tail_prices = {}
    for row in api["data"]:
        stamp = row["time"]
        if row["asset"] != "btc" or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?Z", stamp):
            raise ValueError("wrong asset or daily API label")
        c = Close(_day(stamp[:10]), Decimal(row["PriceUSD"]))
        if c.label in tail_prices:
            raise ValueError("duplicate API date")
        tail_prices[c.label] = c.usd
    overlap = history.keys() & tail_prices.keys()
    if not overlap or any(history[day] != tail_prices[day] for day in overlap):
        raise ValueError("archive and API date overlap absent or prices differ")
    if max(tail_prices) <= max(history):
        raise ValueError("API tail does not extend archive")
    history.update(tail_prices)
    days = sorted(history)
    if (days[-1] - days[0]).days + 1 != len(days):
        raise ValueError("joined series contains missing labels")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(("label", "usd"))
    writer.writerows((day.isoformat(), str(history[day])) for day in days)
    return buf.getvalue().encode("utf-8")
