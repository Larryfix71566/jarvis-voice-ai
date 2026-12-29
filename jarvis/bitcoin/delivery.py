"""Show the private daily chart when Larry asks for it (WS-27 Option 2).

The host answers these requests itself: no model sees the request, the prices
or the card. Off unless JARVIS_BITCOIN_SNAPSHOT_DIR names a local folder
holding snapshot.csv and manifest.json. Nothing here fetches prices.
"""

from __future__ import annotations

import logging
import os
import re
import time
import uuid
from asyncio import to_thread
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

from .card import TITLE, BitcoinCard, build_card
from .daily import replay
from .snapshot import load

_logger = logging.getLogger(__name__)

ENV = "JARVIS_BITCOIN_SNAPSHOT_DIR"
TOOL = "bitcoin_chart"
IMAGE_PATH = "/api/graph/bitcoin/image.png"
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024  # 16 years of closes is about 130 KB.
MAX_MANIFEST_BYTES = 64 * 1024

SHOWN = "The Bitcoin daily chart is on your screen."
STALE = "The Bitcoin chart is on your screen, but it has no fresh daily close, so there’s no fresh call."
UNAVAILABLE = "I couldn’t read a verified Bitcoin daily close, so there’s no fresh call."
NOT_HERE = "The Bitcoin chart only shows in Mortimer on your Mac."
NOT_SENT = "I couldn’t put the Bitcoin chart on your screen."

# The whole list. A question about the price now, the news or what to do is
# not in it: this only knows the last daily close, so those stay with the model.
_COIN = r"(?:bitcoin|btc)(?:'s)?"
_THING = (r"(?:daily (?:price )?(?:chart|close|graph)|(?:price )?(?:chart|graph)|"
          r"research(?: card)?|recovery (?:rule|chart))")
_REQUEST = re.compile(
    r"(?:(?:hey |ok |okay )?mortimer )?(?:please )?"
    r"(?:(?:can|could|would|will) you (?:please )?)?"
    r"(?:(?:show|give|get) (?:me |us )?|(?:open|display|bring up|pull up|put up) |"
    r"(?:let me see|i want to see|i'd like to see|what's|what is|where's|where is|how's|how is) )?"
    rf"(?:the |my |a |today's )?(?:latest |current )?{_COIN} {_THING}(?: please| mortimer)?")


def is_request(text: object) -> bool:
    """Whether a finished turn asks for this chart and nothing else."""
    if type(text) is not str or len(text) > 160:
        return False
    said = re.sub(r"[.,!?]", " ", text.lower().replace("’", "'"))
    return _REQUEST.fullmatch(" ".join(said.split())) is not None


def snapshot_dir() -> Path | None:
    """The configured folder; None (off) when it is unset or not absolute."""
    raw = (os.environ.get(ENV) or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        _logger.warning("bitcoin_snapshot_dir_refused reason=not_absolute")
        return None
    return path


def _read(directory: Path, now: datetime) -> tuple[BitcoinCard, bool]:
    """The card from verified rows fixed by ``now``, and whether it is fresh."""
    snapshot, manifest = directory / "snapshot.csv", directory / "manifest.json"
    if (snapshot.stat().st_size > MAX_SNAPSHOT_BYTES
            or manifest.stat().st_size > MAX_MANIFEST_BYTES):
        raise ValueError("snapshot is too large")
    states = replay(close for close in load(snapshot, manifest) if close.fix <= now)
    # A day counts as missed from midnight UTC, with no allowance for the
    # provider being late: the card then says so instead of reusing yesterday.
    expected = now.replace(hour=0, minute=0, second=0, microsecond=0)
    fresh = bool(states) and states[-1].close.fix >= expected
    return build_card(states, expected_fix_utc=expected), fresh


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def read_card(now: datetime | None = None) -> tuple[BitcoinCard, bool]:
    """Never raises: anything unreadable or unverified is the empty card."""
    directory = snapshot_dir()
    if directory is not None:
        try:
            return _read(directory, now or _utc_now())
        except Exception as exc:  # noqa: BLE001 - only the type; a path or row is private
            _logger.warning("bitcoin_snapshot_unusable type=%s", type(exc).__name__)
    return build_card((), expected_fix_utc=None), False


def chart_png() -> bytes | None:
    """The image the sidecar serves at IMAGE_PATH, or None for a 404."""
    from .chart import render_png

    card, _ = read_card()
    try:
        return render_png(card)
    except Exception as exc:  # noqa: BLE001 - the card's text already has every figure
        _logger.warning("bitcoin_chart_not_drawn type=%s", type(exc).__name__)
        return None


def display_payload(card: BitcoinCard) -> dict:
    """A private card. ``local_only`` keeps it off other displays, sharing,
    export and saved history; the app draws one image for this exact tool."""
    from jarvis.urls import admin_url

    result = card.result(authorized_image_url=admin_url().rstrip("/") + IMAGE_PATH)
    return {
        "kind": result["kind"], "title": TITLE, "body": result["body"],
        "images": result["images"], "basemap_images": [], "links": [],
        "agent": "Mortimer", "run_id": "", "ts": time.time(), "surface": "window",
        "tool": TOOL, "data_policy": "local_only", "result_id": str(uuid.uuid4()),
    }


async def answer(text: str, *, eligible: Callable[[], bool],
                 send: Callable[[dict], Awaitable[None]]) -> str | None:
    """Send the card and return the sentence to speak; None when ``text`` is
    not this request or the feature is off, so the turn goes on as usual."""
    if snapshot_dir() is None or not is_request(text):
        return None
    if not eligible():
        _logger.info("bitcoin_card_refused reason=not_eligible")
        return NOT_HERE
    card, fresh = await to_thread(read_card)
    try:
        await send(display_payload(card))
    except Exception as exc:  # noqa: BLE001 - never claim a card that was not sent
        _logger.warning("bitcoin_card_not_sent type=%s", type(exc).__name__)
        return NOT_SENT
    _logger.info("bitcoin_card_sent points=%d fresh=%s", len(card.points), fresh)
    return SHOWN if fresh else STALE if card.points else UNAVAILABLE
