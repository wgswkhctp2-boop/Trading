"""Offline studies: no look-ahead, correct costs, correct archive parsing. No network."""

import io
import zipfile
from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.schemas import MarketCandle
from app.research import binance_history, signal_study, slow_trend
from tests.conftest import make_candles


def daily(closes):
    start = datetime(2024, 1, 1, tzinfo=UTC)
    return [
        MarketCandle(timestamp=start + timedelta(days=i), open=c, high=c, low=c, close=c)
        for i, c in enumerate(closes)
    ]


def archive(text):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("x.csv", text)
    return buffer.getvalue()


def test_archive_milliseconds_and_microseconds():
    rows = "1704067200000,1,3,0.5,2,9\n1735689600000000,2,4,1,3,9\n"
    assert [c.timestamp for c in binance_history.parse(archive(rows))] == [
        datetime(2024, 1, 1, tzinfo=UTC),
        datetime(2025, 1, 1, tzinfo=UTC),
    ]


def test_months_cross_a_year():
    span = binance_history.months(date(2023, 11, 5), date(2024, 2, 1))
    assert span == ["2023-11", "2023-12", "2024-01", "2024-02"]


def test_corrupt_download_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(binance_history, "CACHE", tmp_path)
    monkeypatch.setattr(
        binance_history, "_get", lambda url: b"0 x" if url.endswith("CHECKSUM") else b"zip"
    )
    with pytest.raises(RuntimeError, match="checksum"):
        binance_history.load("1d", date(2024, 1, 1), date(2024, 1, 1))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "side,last,expected", [(1, 90.0, -150), (-1, 110.0, -150), (1, 110.0, 300)]
)
def test_signal_trade_uses_project_exits(side, last, expected):
    candles = make_candles([100.0, 100.0, last, *[last] * 8], spread=0)
    exit_bar, result = signal_study.trade(candles, 0, side, atr_pct=1.0)
    assert exit_bar == 2 and result == pytest.approx(expected)


def test_day_clusters_do_not_count_as_independent_trades():
    one_day = {date(2024, 1, 1): [1.0] * 50, date(2024, 1, 2): [-1.0] * 40}
    n, mean, t = signal_study.clustered(one_day)
    assert n == 90 and mean > 0 and t < 1


def test_costs_are_charged_on_both_sides():
    assert slow_trend.simulate([100, 100], [1], cost=0.01).total_pct == pytest.approx(-1.99)
    flip = slow_trend.simulate([100, 100, 100], [1, -1], cost=0.01)
    assert flip.total_pct == pytest.approx((0.99 * 0.98 * 0.99 - 1) * 100)


def test_position_earns_the_open_to_open_move():
    assert slow_trend.simulate([100, 110, 99], [1, 0], cost=0).total_pct == pytest.approx(10)
    assert slow_trend.simulate([100, 90], [-1], cost=0).total_pct == pytest.approx(10)


def test_slow_rules_decide_on_sunday_and_never_look_ahead():
    closes = [100 + (i * 37 % 23) + i / 5 for i in range(320)]
    candles = daily(closes)
    for rule in slow_trend.RULES.values():
        full = slow_trend.positions(candles, rule)
        assert full[:300] == slow_trend.positions(candles[:300], rule)
        changed = daily(closes[:299] + [1e6] * 21)
        assert slow_trend.positions(changed, rule)[:300] == full[:300]
        changes = [i for i in range(201, 320) if full[i] != full[i - 1]]
        assert all(candles[i].timestamp.weekday() == 0 for i in changes)
