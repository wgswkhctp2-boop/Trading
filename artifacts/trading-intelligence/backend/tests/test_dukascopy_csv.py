"""Dukascopy CSV layouts, and trading costs in the backtest."""

from datetime import UTC, datetime

import pytest

from app.data.csv_candles import CsvFormatError, parse_csv
from app.research.backtest import run_backtest
from app.services.demo_trading import demo_trading_service


def test_gmt_export_drops_closed_market_bars_and_ignores_broker_offset():
    text = (
        "Gmt time,Open,High,Low,Close,Volume\n"
        "05.01.2024 21:45:00.000,1.0941,1.0943,1.0940,1.0942,812.5\n"
        "05.01.2024 22:00:00.000,1.0942,1.0942,1.0942,1.0942,0\n"
        "07.01.2024 22:00:00.000,1.0944,1.0946,1.0943,1.0945,120.1\n"
    )
    candles, report = parse_csv(text, tz_offset_hours=2)
    assert report.layout == "dukascopy"
    assert report.rejected == {"closed_market_flat": 1}
    assert [c.timestamp for c in candles] == [
        datetime(2024, 1, 5, 21, 45, tzinfo=UTC),
        datetime(2024, 1, 7, 22, 0, tzinfo=UTC),
    ]


def test_local_time_export_uses_the_stated_offset():
    head = "Local time,Open,High,Low,Close,Volume\n"
    prices = ",1.1,1.2,1.0,1.1,5\n"
    candles, _ = parse_csv(
        head
        + "02.01.2024 01:00:00.000 GMT+0100"
        + prices
        + "02.07.2024 02:00:00.000 GMT+0200"
        + prices
    )
    assert [c.timestamp.hour for c in candles] == [0, 0]
    _, report = parse_csv(head + "02.01.2024 01:00:00.000" + prices)
    assert report.rejected == {"unparseable": 1}


def test_dukascopy_node_epoch_milliseconds():
    text = "timestamp,open,high,low,close\n1704153600000,1.1,1.2,1.0,1.1\n"
    candles, _ = parse_csv(text, tz_offset_hours=3)
    assert candles[0].timestamp == datetime(2024, 1, 2, tzinfo=UTC)


@pytest.mark.parametrize(
    "header", ["Gmt time,Ask,Bid,AskVolume,BidVolume", "timestamp,askPrice,bidPrice"]
)
def test_tick_files_are_refused_with_a_hint(header):
    with pytest.raises(CsvFormatError, match="tick"):
        parse_csv(header + "\n1704153600000,1.1,1.1\n")


def test_unknown_time_zone_column_is_refused():
    with pytest.raises(CsvFormatError, match="GMT"):
        parse_csv("Time (EET),Open,High,Low,Close\n2024.01.02 00:00:00,1,1,1,1\n")


def test_cost_reduces_every_trade():
    candles = demo_trading_service.get_candles("SPX", 1000)
    free, paid = (run_backtest(candles, "SPX", trade_cost=c) for c in (0.0, 2.0))
    assert free.trades > 0 and paid.cost_per_trade == 2.0
    assert paid.trade_list[0].r_multiple < free.trade_list[0].r_multiple
    assert paid.net_return_pct < free.net_return_pct
