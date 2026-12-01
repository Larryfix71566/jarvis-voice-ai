"""Retrospective summaries computed only from the daily replay table."""

from decimal import Decimal, localcontext

from .daily import DAY, METHOD, PRECISION, WATCH, replay

D0 = Decimal(0)
D1 = Decimal(1)


def _ratio(after, before):
    return after / before - D1


def _date(state):
    return state.close.label.isoformat()


def _event(state):
    return {"label": _date(state), "fix": state.close.fix.isoformat(), "close": state.close.usd}


def _future(states, i, days):
    j = i + days
    if j < len(states):
        return _event(states[j]) | {"return": _ratio(states[j].close.usd, states[i].close.usd)}
    return None


def _drawdown(states, begin, end):
    peak = states[begin].close.usd
    worst = D0
    for price in (s.close.usd for s in states[begin:end + 1]):
        peak = max(peak, price)
        worst = min(worst, _ratio(price, peak))
    return worst


def _bears(states):
    bears, outside = [], []
    segments = {}
    for i, state in enumerate(states):
        if state.bear_start is not None:
            segments.setdefault(state.bear_start.label, []).append(i)
        elif state.fired:
            outside.append(_event(state))
    for indices in segments.values():
        first, last = indices[0], indices[-1]
        low = min(indices, key=lambda i: states[i].close.usd)
        signals = []
        for i in (j for j in indices if states[j].fired):
            available_low = states[i].provisional_low
            after = _future(states, i, 180)
            signals.append(_event(states[i]) | {
                "provisional_low": available_low.usd,
                "delay_from_provisional_low_days": (states[i].close.label - available_low.label).days,
                "above_provisional_low": _ratio(states[i].close.usd, available_low.usd),
                "after_180": after,
                "worst_drawdown_180": _drawdown(states, i, i + 180) if after is not None else None,
            })
        bears.append({
            "start": _event(states[first]),
            "end_new_high": _event(states[last + 1]) if last + 1 < len(states) else None,
            "retrospective_low": _event(states[low]),
            "broken_lows": [_event(states[i]) for i in indices if states[i].low_broken],
            "first_partial": next((_event(states[i]) for i in indices if states[i].stance == WATCH), None),
            "first_signal": signals[0] if signals else None,
            "signals": signals,
            "reversals": [_event(states[i]) for i in indices if states[i].reversed],
            "retests": [_event(states[i]) for i in indices if states[i].retest],
        })
    return bears, outside


def _episodes(states, field, bears):
    below = [
        i for i, s in enumerate(states)
        if (avg := getattr(s, field)) is not None and s.close.usd < avg
    ]
    groups = []
    for i in below:
        if not groups or i - groups[-1][-1] > 90:
            groups.append([])
        groups[-1].append(i)
    result = []
    for group in groups:
        start, end = group[0], group[-1]
        streak = longest = 1
        for a, b in zip(group, group[1:]):
            streak = streak + 1 if b == a + 1 else 1
            longest = max(longest, streak)
        floor = min(states[i].close.usd for i in range(start, end + 1))
        result.append({
            "start": _event(states[start]), "last_below": _event(states[end]),
            "days_below": len(group), "longest_run": longest,
            "change_to_episode_minimum": _ratio(floor, states[start].close.usd),
            "after_180": _future(states, start, 180), "after_365": _future(states, start, 365),
        })
    missed, unavailable = [], []
    for b in bears:
        members = [
            s for s in states
            if _date(s) >= b["start"]["label"]
            and (b["end_new_high"] is None or _date(s) < b["end_new_high"]["label"])
        ]
        with_average = [s for s in members if getattr(s, field) is not None]
        if not any(s.close.usd < getattr(s, field) for s in with_average):
            (missed if len(with_average) == len(members) else unavailable).append(b["start"]["label"])
    return {"episodes": result, "bears_missed": missed, "bears_insufficient_coverage": unavailable}


def _regimes(states):
    flips = [i for i, s in enumerate(states) if s.regime_flip == s.close]
    compounded = {"Bull": D1, "Bear": D1}
    for a, b in zip(states, states[1:]):
        if a.regime is not None:
            compounded[a.regime] *= b.close.usd / a.close.usd
    changes = []
    for idx, i in enumerate(flips):
        j = flips[idx + 1] if idx + 1 < len(flips) else None
        change = None if j is None else _ratio(states[j].close.usd, states[i].close.usd)
        direction = states[i].regime
        changes.append(_event(states[i]) | {
            "direction": direction, "return_to_next_flip": change,
            "moved_in_direction": None if change is None else (change > 0 if direction == "Bull" else change < 0),
        })
    return {"flips": changes, "moved_in_direction": sum(c["moved_in_direction"] is True for c in changes),
            "completed": max(0, len(changes) - 1), "compounded_multiplier": compounded}


def historical(closes, *, snapshot_sha256):
    """Return counts and raw observations; reject gaps for full-history claims."""
    states = replay(closes)
    if not states:
        raise ValueError("empty history")
    if any(b.close.label - a.close.label != DAY for a, b in zip(states, states[1:])):
        raise ValueError("missing daily labels: cannot report complete history")
    with localcontext(PRECISION):
        bears, outside = _bears(states)
        firsts = [b["first_signal"] for b in bears if b["first_signal"] is not None]
        complete = [s for s in firsts if s["after_180"] is not None]
        return {
            "method": METHOD, "snapshot_sha256": snapshot_sha256,
            "first": _event(states[0]), "last": _event(states[-1]),
            "rows": len(states), "bears": bears, "outside_bear_firings": outside,
            "counts": {
                "bears": len(bears),
                "completed_bears": sum(b["end_new_high"] is not None for b in bears),
                "bears_with_signal": len(firsts),
                "within_bear_firings": sum(len(b["signals"]) for b in bears),
                "outside_bear_firings": len(outside),
                "reversals": sum(s.reversed for s in states),
                "first_signals_with_180_days": len(complete),
                "first_signals_lower_at_180_days": sum(s["after_180"]["return"] < 0 for s in complete),
            },
            "four_year": _episodes(states, "prior1460_average", bears),
            "variant_200_week": _episodes(states, "prior1400_average", bears),
            "regimes": _regimes(states),
        }
