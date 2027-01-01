"""Daily signals: each one on its own, agreement, and no look-ahead. No network."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.analytics.daily import HISTORY_DAYS, position, votes
from app.domain.schemas import MarketCandle
from app.research.consensus_study import series


def days(closes):
    start = datetime(2024, 1, 1, tzinfo=UTC)
    return [
        MarketCandle(timestamp=start + timedelta(days=i), open=c, high=c, low=c, close=c)
        for i, c in enumerate(closes)
    ]


def test_steady_rise_and_fall():
    up = [100 + i for i in range(HISTORY_DAYS)]
    assert all(votes(days(up)).values())
    assert not any(votes(days(up[::-1])).values())


def test_flat_prices_are_not_a_trend():
    assert not any(votes(days([100.0] * HISTORY_DAYS)).values())


def test_breakout_stays_on_until_the_twenty_day_low_breaks():
    jump = [100.0] * 200 + [110.0]
    name = "55/20-day breakout"
    assert votes(days(jump + [105.0] * 99))[name]
    assert not votes(days(jump + [105.0] * 98 + [104.0]))[name]


def test_needs_the_exact_history():
    with pytest.raises(ValueError):
        votes(days([100.0] * (HISTORY_DAYS - 1)))


def test_two_signals_keep_what_is_held_but_open_nothing():
    assert [position(n, False) for n in range(5)] == [False, False, False, True, True]
    assert [position(n, True) for n in range(5)] == [False, False, True, True, True]


def test_a_decision_is_traded_the_next_day():
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(7)]
    counts = [None, 3, 2, 1, 4, 0, 0]
    assert series(counts, dates, (3, 1, False)) == [0, 0, 1, 1, 0, 1, 0]
