"""Chart-first result content. The calling host owns authorization and delivery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .daily import DAY, MET, DayState

TITLE = "Bitcoin daily close"
DAYS_SHOWN = 365


def _usd(value):
    return "unavailable" if value is None else f"${value:,.2f}"


@dataclass(frozen=True)
class BitcoinCard:
    points: tuple[DayState, ...]
    a11y: str
    body: str

    def result(self, *, authorized_image_url: str | None = None) -> dict:
        """Build legacy fallbacks and v1 content blocks, not a display envelope.

        The URL must name an already authorized local host asset. These
        fragments may only go to the intended local UI, never a model or a
        public result composer. Host wiring chooses whether blocks are allowed
        for the delivery policy and supplies request identity separately.
        """
        images = [authorized_image_url] if self.points and _local_asset(authorized_image_url) else []
        blocks = []
        if images:
            blocks.append({"id": "btc-daily-chart", "type": "media", "images": images[:], "a11y": self.a11y})
        blocks.append({"id": "btc-daily-details", "type": "text", "format": "plain", "text": self.body})
        return {
            "kind": "image" if images else "markdown", "title": TITLE,
            "body": self.body, "images": images, "links": [], "basemap_images": [],
            "blocks": blocks,
        }


def _local_asset(value):
    if (
        not isinstance(value, str) or not value or len(value) > 2048
        or not value.isascii() or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme in ("http", "https")
            and url.hostname in {"127.0.0.1", "::1"}
            and url.netloc in {f"127.0.0.1:{url.port}", f"[::1]:{url.port}"}
            and url.port is not None and url.port > 0
            and url.path.startswith("/api/graph/") and url.path.endswith("/image.png")
            and all(segment not in (".", "..") for segment in url.path.split("/"))
            and not any(c in url.path for c in ("\\", "%"))
            and not url.query and not url.fragment
        )
    except ValueError:
        return False


def build_card(
    states: tuple[DayState, ...], *, expected_fix_utc: datetime | None,
) -> BitcoinCard:
    """Use already verified replay rows, and do not infer a freshness policy."""
    if expected_fix_utc is not None and (
        expected_fix_utc.utcoffset() != timedelta(0)
        or any((expected_fix_utc.hour, expected_fix_utc.minute, expected_fix_utc.second, expected_fix_utc.microsecond))
    ):
        raise ValueError("expected fix must be UTC midnight")
    if not states:
        return BitcoinCard((), "Bitcoin data unavailable.", "No fresh call. No verified Bitcoin daily close is available.")
    if any(a.close.label >= b.close.label for a, b in zip(states, states[1:])):
        raise ValueError("expected chronologically ordered daily states")

    state = states[-1]
    cutoff = state.close.fix
    start = cutoff.date() - (DAYS_SHOWN - 1) * DAY
    points = tuple(p for p in states if p.close.fix.date() >= start)
    if expected_fix_utc is None or cutoff < expected_fix_utc:
        stance = "No fresh call"
        next_step = "Wait for a fresh verified daily close."
    elif state.stance is None:
        stance = "No fresh call"
        next_step = "The recovery rule needs consecutive daily data before it can be evaluated."
    elif state.stance == MET:
        stance = MET
        next_step = "Watch whether the close holds above the 200-day average. This is not proof of a bull market."
    else:
        stance = state.stance
        remaining = []
        if state.consecutive_above < 7:
            remaining.append(f"seven straight closes above their 200-day averages ({state.consecutive_above} of 7 so far)")
        if not state.breakout:
            remaining.append(f"a close strictly above the prior 84-day high ({_usd(state.prior84_high)})")
        next_step = "Watch for " + " and ".join(remaining) + "."

    cut = f"{cutoff:%Y-%m-%d %H:%M} UTC"
    low = _usd(state.provisional_low.usd) if state.provisional_low is not None else "unavailable"
    details = [
        f"{stance}. {next_step}",
        f"As of {cut} (Coin Metrics PriceUSD label {state.close.label}).",
        f"Close {_usd(state.close.usd)}. 200-day average {_usd(state.average200)}.",
        f"Prior 84-day high {_usd(state.prior84_high)}; low {_usd(state.prior84_low)}. Provisional low {low}.",
    ]
    events = []
    for item in points:
        markers = (
            (item.fired, "recovery rule met"), (item.reversed, "reversal"),
            (item.retest, "low retest"), (item.low_broken, "lower provisional low"),
        )
        events.extend(
            f"{item.close.fix:%Y-%m-%d}: {name} at {_usd(item.close.usd)}"
            for occurs, name in markers if occurs
        )
    if events:
        details.append("Recent markers (UTC): " + "; ".join(events[-5:]) + ".")
    if all(b.close.label - a.close.label == DAY for a, b in zip(states, states[1:])):
        bears = {p.bear_start.label for p in states if p.bear_start}
        with_signal = {p.bear_start.label for p in states if p.bear_start and p.fired}
        if bears:
            details.append(
                f"History in this snapshot: rule met in {len(with_signal)} of {len(bears)} bear periods "
                f"({len(bears - with_signal)} without a signal so far). Counts are not odds."
            )
    a11y = (
        f"Bitcoin daily close {_usd(state.close.usd)} as of {cut}. "
        f"200-day average {_usd(state.average200)}. Prior 84-day high {_usd(state.prior84_high)}, "
        f"low {_usd(state.prior84_low)}. Provisional low {low}. {stance}."
    )
    return BitcoinCard(points, a11y[:300], "\n\n".join(details))
