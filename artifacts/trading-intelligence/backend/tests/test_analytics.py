"""Stage 2: analytics are deterministic and fail closed on bad data."""

import math
from datetime import timedelta

from app.analytics import compute
from app.analytics.features import MIN_BARS, adx, atr, bollinger, compute_features, ema, roc
from tests.conftest import make_candles


def test_same_input_same_output(demo_candles):
    a = compute(demo_candles, "SPX", "c1")
    b = compute(list(demo_candles), "SPX", "c1")
    assert a.model_dump() == b.model_dump()


def test_four_signals_one_per_module(demo_candles):
    report = compute(demo_candles, "SPX", "c1")
    assert sorted(s.agentId for s in report.signals) == [
        "market-analyst",
        "pattern-hunter",
        "trend-hunter",
        "volatility-analyst",
    ]
    assert all(s.cycleId == "c1" and s.dataLabel == "SIMULATED" for s in report.signals)


def test_ema_matches_hand_calculation():
    values = [1, 2, 3, 4, 5, 6]
    out = ema(values, 3)
    assert out[:2] == [None, None]
    assert out[2] == 2.0
    assert math.isclose(out[3], 0.5 * 4 + 0.5 * 2.0)


def test_roc():
    assert roc([100, 110, 121], 1)[2] == 10.0


def test_flat_series_has_zero_volatility_features():
    candles = make_candles([100.0] * 80, spread=0.0)
    assert atr(candles)[-1] == 0.0
    assert bollinger([c.close for c in candles])[3][-1] == 0.0


def test_uptrend_is_detected():
    closes = [100 * (1.003**i) for i in range(120)]
    candles = make_candles(closes)
    f = compute_features(candles)
    adx_series, pdi, mdi = adx(candles)
    assert f.ema_fast > f.ema_slow and f.roc > 0 and pdi[-1] > mdi[-1]
    report = compute(candles, "TEST", "c1")
    assert report.regime.structure == "trend_up"
    trend = next(s for s in report.signals if s.agentId == "trend-hunter")
    assert trend.direction == "LONG" and trend.regimeOk and trend.conviction > 0.5


def test_downtrend_is_detected():
    closes = [100 * (0.997**i) for i in range(120)]
    report = compute(make_candles(closes), "TEST", "c1")
    assert report.regime.structure == "trend_down"
    trend = next(s for s in report.signals if s.agentId == "trend-hunter")
    assert trend.direction == "SHORT"


def test_short_series_fails_closed():
    report = compute(make_candles([100.0 + i for i in range(MIN_BARS - 1)]), "TEST", "c1")
    assert all(s.direction == "NEUTRAL" and s.dataQuality == "DEGRADED" for s in report.signals)


def test_stale_series_fails_closed(demo_candles):
    later = demo_candles[-1].timestamp + timedelta(hours=2)
    report = compute(demo_candles, "SPX", "c1", now=later)
    assert all(s.dataQuality == "STALE" and s.direction == "NEUTRAL" for s in report.signals)


def test_gap_in_series_is_degraded(demo_candles):
    candles = list(demo_candles)
    del candles[-10]
    report = compute(candles, "SPX", "c1")
    assert all(s.dataQuality == "DEGRADED" for s in report.signals)
