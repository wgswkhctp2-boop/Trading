"""The web app's backtest and indicators are computed from candles, not made up."""

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.schemas import BacktestInput, MarketCandle
from app.services import demo_backtest as engine
from app.services.demo_trading import _SYMBOLS, demo_trading_service


def candles(closes: list[float]) -> list[MarketCandle]:
    start = datetime(2024, 1, 1, tzinfo=UTC)
    opens = [closes[0], *closes[:-1]]
    return [
        MarketCandle(
            timestamp=start + timedelta(hours=i), open=o, high=max(o, c), low=min(o, c), close=c
        )
        for i, (o, c) in enumerate(zip(opens, closes, strict=True))
    ]


def request(strategy: str, symbol: str) -> BacktestInput:
    return BacktestInput(strategyId=strategy, symbol=symbol, interval="1M", startingCapital=10_000)


def test_results_include_losses():
    results = [
        demo_trading_service.run_backtest(request(strategy, symbol)).netReturnPercent
        for strategy in engine.STRATEGIES
        for symbol in _SYMBOLS
    ]
    assert min(results) < 0
    assert len(set(results)) > 10


def test_flat_prices_give_no_trades():
    outcome = engine.run_backtest("volatility-breakout", candles([100.0] * 100), 10_000)
    assert outcome.trades_count == 0 and outcome.net_return_percent == 0


@pytest.mark.parametrize("strategy", engine.STRATEGIES)
def test_trades_add_up_to_the_final_equity(strategy):
    prices = demo_trading_service._market_candles("NVDA", "1W")
    first = engine.run_backtest(strategy, prices, 10_000).trades[0]
    # Cut right after the first exit, unless a new position opened on that same bar.
    outcome = engine.run_backtest(strategy, prices[: first.exit_index + 1], 10_000)
    assert outcome.trades == [first]
    assert outcome.equity_curve[-1][1] == pytest.approx(10_000 + first.pnl, abs=10)
    assert outcome.net_return_percent == round((outcome.equity_curve[-1][1] / 10_000 - 1) * 100, 2)


def test_round_trip_pays_both_fees():
    rise = [100.0] * 30 + [101.0] + [101.0] * 10
    outcome = engine.run_backtest("volatility-breakout", candles(rise), 10_000)
    assert outcome.trades_count == 1 and outcome.trades[0].pnl < 0
    assert outcome.equity_curve[-1][1] == pytest.approx(10_000 + outcome.trades[0].pnl, abs=0.02)


def test_market_indicators_come_from_the_candles():
    full = demo_trading_service._market_candles("SPY", "1D")
    market = demo_trading_service.get_market("SPY", "1D")
    assert market.candles == full[-48:]
    shown = {i.name: i.value for i in market.indicators}
    series = engine.build_series(full)
    assert shown["EMA 20"] == round(series.ema_fast[-1], 5)
    assert shown["RSI 14"] == round(series.rsi[-1], 1)


def test_unknown_names_are_rejected():
    with pytest.raises(KeyError):
        demo_trading_service.run_backtest(request("nope", "SPY"))
    with pytest.raises(KeyError):
        demo_trading_service.get_market("NOPE", "1D")
