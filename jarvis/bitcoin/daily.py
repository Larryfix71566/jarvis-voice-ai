"""Compute daily state without any network, clock, UI or account access."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Context, Decimal, localcontext

METHOD = "ws27-priceusd-v1"
DAY = timedelta(days=1)
UTC = timezone.utc
PRECISION = Context(prec=50)
WAIT = "Wait for confirmation"
WATCH = "Watch the recovery"
MET = "Recovery rule met"


@dataclass(frozen=True)
class Close:
    label: date
    usd: Decimal

    def __post_init__(self):
        if type(self.label) is not date or not self.usd.is_finite() or self.usd <= 0:
            raise ValueError("expected a provider date and a positive finite close")

    @property
    def fix(self) -> datetime:
        return datetime.combine(self.label + DAY, time(), UTC)


@dataclass(frozen=True)
class DayState:
    close: Close
    prior84_high: Decimal | None
    prior84_low: Decimal | None
    average200: Decimal | None
    prior1460_average: Decimal | None
    prior1400_average: Decimal | None
    consecutive_above: int | None
    breakout: bool | None
    stance: str | None
    fired: bool
    reversed: bool
    bear_start: Close | None
    provisional_low: Close | None
    low_broken: bool
    retest: bool
    regime: str | None
    regime_flip: Close | None
    toward_bull: int
    toward_bear: int


class _Window:
    def __init__(self, size):
        self.size = size
        self.values = deque()
        self.total = Decimal(0)

    def append(self, value):
        if len(self.values) == self.size:
            self.total -= self.values.popleft()
        self.values.append(value)
        self.total += value

    def average(self):
        return self.total / self.size if len(self.values) == self.size else None


def replay(closes: Iterable[Close]) -> tuple[DayState, ...]:
    """Replay the fixed rule in chronological order; never backfill a missing day.

    A gap resets continuity-dependent state. A retest is an equal close
    at the provisional low; a strict lower close breaks it. After firing,
    strict loss of the 200-day average (or a new low) marks a reversal.
    """
    with localcontext(PRECISION):
        return tuple(_replay(closes))


def calculate(closes: Iterable[Close]) -> DayState | None:
    """Return the same state that historical replay records at this cutoff."""
    with localcontext(PRECISION):
        state = None
        for state in _replay(closes):
            pass
        return state


def _replay(closes):
    previous = peak = bear = low = latest_flip = None
    above = bull = bear_count = 0
    was_met = active_signal = False
    regime = None
    continuity = 0
    for close in closes:
        if previous is not None and close.label <= previous:
            raise ValueError("closes must be strictly ordered with unique dates")
        if previous is None or close.label != previous + DAY:
            band, ma, long, variant = (_Window(n) for n in (84, 200, 1460, 1400))
            above = bull = bear_count = continuity = 0
            was_met = active_signal = False
            regime = latest_flip = peak = bear = low = None
        previous = close.label
        continuity += 1
        price = close.usd
        hi, lo = (max(band.values), min(band.values)) if len(band.values) == 84 else (None, None)
        average4, average200w = long.average(), variant.average()
        ma.append(price)
        avg = ma.average()
        side = price * ma.size - ma.total if avg is not None else None
        above = above + 1 if side is not None and side > 0 else 0
        breakout = price > hi if hi is not None else None
        ready = avg is not None and breakout is not None and continuity >= 206
        met = ready and above >= 7 and breakout
        stance = (MET if met else WATCH if above or breakout else WAIT) if ready else None
        fired = bool(met and not was_met)
        was_met = bool(met)

        broken = retest = False
        if peak is None or price > peak:
            peak, bear, low = price, None, None
        elif bear is None and price * 2 <= peak:
            bear = low = close
        elif low is not None:
            broken, retest = price < low.usd, price == low.usd
            if broken:
                low = close
        reversed_signal = active_signal and (broken or (side is not None and side < 0))
        if reversed_signal:
            active_signal = False
        if fired:
            active_signal = True

        # Equality pauses the regime counters, unlike the recovery streak.
        if side is not None and continuity > 200:
            if side > 0:
                bull, bear_count = min(bull + 1, 7), 0
            elif side < 0:
                bull, bear_count = 0, min(bear_count + 1, 7)
            target = "Bull" if bull == 7 else "Bear" if bear_count == 7 else None
            if target is not None and target != regime:
                regime, latest_flip = target, close

        yield DayState(
            close, hi, lo, avg, average4, average200w, above if avg is not None else None,
            breakout, stance, fired, reversed_signal, bear, low, broken, retest,
            regime, latest_flip, bull, bear_count,
        )
        for window in (band, long, variant):
            window.append(price)
