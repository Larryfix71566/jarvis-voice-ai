import csv
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from jarvis.bitcoin.daily import METHOD, MET, WAIT, WATCH, Close, calculate, replay
from jarvis.bitcoin.report import historical
from jarvis.bitcoin.snapshot import join_sources, load

DAY = timedelta(days=1)
START = date(2000, 1, 1)


def closes(prices, start=START):
    return tuple(Close(start + i * DAY, Decimal(str(p))) for i, p in enumerate(prices))


def test_fix_day_and_flat_series_are_strict():
    rows = closes([100] * 207)
    state = calculate(rows)
    assert rows[0].fix == datetime(2000, 1, 2, tzinfo=timezone.utc)
    assert state.average200 == state.prior84_high == state.prior84_low == 100
    assert state.stance == WAIT
    assert state.breakout is False
    assert state.consecutive_above == 0
    assert state.regime is None
    assert calculate(rows[:205]).stance is None


def test_v_breakout_six_then_seven_and_reversal():
    prices = [100] * 200 + [45, 40, 40] + list(range(101, 108)) + [39]
    states = replay(closes(prices))
    assert states[201].low_broken
    assert states[202].retest
    assert states[-3].consecutive_above == 6
    assert states[-3].stance == WATCH
    assert states[-2].stance == MET
    assert states[-2].prior84_high == 106
    assert states[-2].fired
    assert states[-2].regime == "Bull"
    assert states[-1].reversed and states[-1].provisional_low.usd == 39


def test_regime_equal_pauses_but_strict_streak_resets():
    # Use exact equality: six close values whose excesses sum to 199.
    states = replay(closes([100] * 200 + [130] * 5 + [149, 101, 149]))
    assert states[-2].average200 == 101
    assert states[-2].consecutive_above == 0 and states[-2].toward_bull == 6
    assert states[-1].regime == "Bull"
    assert states[-1].consecutive_above == 1 and not states[-1].fired


def test_gaps_and_duplicates_do_not_turn_into_contiguous_windows():
    first = closes([100] * 250)
    last = Close(first[-1].label + 2 * DAY, Decimal(150))
    state = calculate(first + (last,))
    assert state.stance is state.prior84_high is state.average200 is state.regime is None
    with pytest.raises(ValueError, match="missing daily"):
        historical(first + (last,), snapshot_sha256="synthetic")
    with pytest.raises(ValueError, match="strictly ordered"):
        replay((first[0], first[0]))


def test_1460_and_1400_means_exclude_current_close():
    rows = closes([100] * 1460 + [120])
    assert calculate(rows[:-1]).prior1460_average is None
    assert calculate(rows).prior1460_average == calculate(rows).prior1400_average == 100


def test_slow_grind_and_future_perturbation_preserve_state():
    rows = closes([100] * 205 + list(range(101, 131)))
    states = replay(rows)
    altered = rows[:213] + closes([1] * 22, start=rows[213].label)
    assert states[:213] == replay(altered)[:213]
    for i in (0, 199, 205, 212, len(rows) - 1):
        assert states[i] == calculate(rows[:i + 1])
    assert sum(s.fired for s in states) == 1


def test_historical_low_is_separate_from_signal_low_and_horizon():
    series = closes([200] + [120] * 199 + [90, 80] + list(range(121, 129)) + [70] * 181 + [201])
    report = historical(series, snapshot_sha256="synthetic")
    bear, = report["bears"]
    first = bear["first_signal"]
    assert first["provisional_low"] == 80
    assert bear["retrospective_low"]["close"] == 70
    assert bear["end_new_high"]["close"] == 201
    assert first["after_180"]["close"] == 70
    assert first["worst_drawdown_180"] < 0
    assert report["counts"]["first_signals_with_180_days"] == 1
    assert report["counts"]["first_signals_lower_at_180_days"] == 1
    unfinished = historical(series[:215], snapshot_sha256="synthetic")
    assert unfinished["bears"][0]["first_signal"]["after_180"] is None
    assert unfinished["counts"]["first_signals_with_180_days"] == 0


def test_snapshot_checksum_coverage_and_fix_validation(tmp_path):
    raw = b"label,usd\n2000-01-01,12.34\n2000-01-02,23.45\n"
    prices, manifest = tmp_path / "prices.csv", tmp_path / "manifest.json"
    prices.write_bytes(raw)
    meta = dict(
        asset="btc", metric="PriceUSD", provider="synthetic", license="fixture",
        sources=["fixture"], method=METHOD, sha256=hashlib.sha256(raw).hexdigest(),
        acquired_utc="2000-01-03T00:00:00Z", fixing="following-utc-midnight",
        rows=2, first_label="2000-01-01", last_label="2000-01-02",
    )
    manifest.write_text(json.dumps(meta))
    assert load(prices, manifest) == closes(["12.34", "23.45"])
    prices.write_bytes(raw + b"\n")
    with pytest.raises(ValueError, match="checksum"):
        load(prices, manifest)
    prices.write_bytes(raw)
    manifest.write_text(json.dumps(meta | {"acquired_utc": "2000-01-02T00:00:00Z"}))
    with pytest.raises(ValueError, match="before-fix"):
        load(prices, manifest)
    manifest.write_text(json.dumps(meta | {"rows": 3}))
    with pytest.raises(ValueError, match="coverage"):
        load(prices, manifest)


def test_archive_join_rejects_overlap_disagreement_and_partial_api():
    archive = b"time,PriceUSD\n2000-01-01,1.0\n2000-01-02,2.0\n"
    a = {"asset": "btc", "time": "2000-01-02T00:00:00.000Z", "PriceUSD": "2"}
    b = {"asset": "btc", "time": "2000-01-03T00:00:00Z", "PriceUSD": "3"}

    def api(*rows, **kwargs):
        return json.dumps({"data": rows} | kwargs).encode()

    joined = join_sources(archive, api(a, b))
    result = list(csv.DictReader(joined.decode().splitlines()))
    assert [r["label"] for r in result] == ["2000-01-01", "2000-01-02", "2000-01-03"]
    with pytest.raises(ValueError, match="overlap"):
        join_sources(archive, api(a | {"PriceUSD": "2.01"}, b))
    with pytest.raises(ValueError, match="all requested pages"):
        join_sources(archive, api(a, b, next_page_token="opaque"))
    with pytest.raises(ValueError, match="missing labels"):
        join_sources(archive, api(a, b | {"time": "2000-01-04T00:00:00Z"}))


def test_regime_whipsaw_and_outside_bear_signal():
    states = replay(closes([100] * 200 + list(range(101, 108)) + list(range(99, 92, -1))))
    assert states[206].regime == "Bull"
    assert states[212].regime == "Bull"
    assert states[213].regime == "Bear"
    assert states[213].regime_flip == states[213].close
    report = historical(tuple(s.close for s in states), snapshot_sha256="synthetic")
    assert report["counts"]["outside_bear_firings"] == 1
    assert report["regimes"]["completed"] == 1


def test_levels_and_breakout_same_fix_when_band_rolls():
    rows = closes([100] * 200 + [180] + [100] * 84 + list(range(101, 108)))
    states = replay(rows)
    assert states[284].prior84_high == 180 and not states[284].breakout
    assert states[285].prior84_high == 100 and states[285].breakout
    assert states[285].stance == WATCH
    assert states[-1].stance == MET
