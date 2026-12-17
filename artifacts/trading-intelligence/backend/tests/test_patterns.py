"""Stage 3: pattern claims that do not match the data are rejected and logged."""

import logging
from datetime import timedelta

from app.analytics import compute
from app.analytics.features import compute_features
from app.analytics.patterns import PatternClaim, detect, validate_claims
from app.domain.schemas import MarketCandle
from tests.conftest import T0, make_candles


def _bar(i, o, h, lo, c):
    return MarketCandle(timestamp=T0 + timedelta(minutes=15 * i), open=o, high=h, low=lo, close=c)


def test_bullish_engulfing_detected_and_valid():
    candles = [_bar(0, 101, 101.5, 99.5, 100), _bar(1, 99.8, 102.2, 99.6, 102)]
    claims = detect(candles, atr=1.0)
    assert PatternClaim("bullish_engulfing", 1) in claims
    assert validate_claims(claims, candles, atr=1.0) == claims


def test_false_claim_is_rejected_and_logged(caplog):
    # Two rising bars: nothing engulfs anything bearish.
    candles = [_bar(0, 100, 101, 99.5, 100.5), _bar(1, 100.5, 101.5, 100.2, 101.2)]
    bogus = [
        PatternClaim("bearish_engulfing", 1, source="external"),
        PatternClaim("hammer", 5, source="external"),
        PatternClaim("head_and_shoulders", 1, source="external"),
    ]
    with caplog.at_level(logging.WARNING, logger="app.analytics.patterns"):
        assert validate_claims(bogus, candles, atr=1.0) == []
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "bearish_engulfing" in messages and "outside the series" in messages
    assert "unknown pattern" in messages


def test_injected_false_claim_does_not_reach_signal(demo_candles, caplog):
    f = compute_features(demo_candles)
    last = len(demo_candles) - 1
    # Pick a claim the data does not support at the newest bar.
    claim = next(
        PatternClaim(name, last, source="external")
        for name in ("bullish_engulfing", "bearish_engulfing", "hammer", "shooting_star")
        if not validate_claims([PatternClaim(name, last)], demo_candles, f.atr)
    )
    honest = compute(demo_candles, "SPX", "c1")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.analytics.patterns"):
        report = compute(demo_candles, "SPX", "c1", extra_pattern_claims=[claim])
    assert any("Rejected pattern claim" in r.getMessage() for r in caplog.records)
    pattern = next(s for s in report.signals if s.agentId == "pattern-hunter")
    honest_pattern = next(s for s in honest.signals if s.agentId == "pattern-hunter")
    assert pattern == honest_pattern


def test_hammer_and_shooting_star():
    hammer = _bar(0, 100, 100.2, 97, 100.1)
    star = _bar(1, 100, 103, 99.8, 99.9)
    claims = detect([_bar(-1, 100, 100.5, 99.5, 100), hammer, star], atr=2.0)
    names = {(c.name, c.index) for c in claims}
    assert ("hammer", 1) in names and ("shooting_star", 2) in names


def test_flat_series_has_no_patterns():
    candles = make_candles([100.0] * 10, spread=0.0)
    assert detect(candles, atr=1.0) == []
