"""Candle-driven backtest engine for the demo workspace.

Each strategy is a small, explicit rule set evaluated bar by bar against the same
generated series that ``/api/trading/market`` serves. Trades pay commission and
slippage, positions are marked to market on every bar, and drawdown is measured
from the resulting equity curve — so a losing run stays losing instead of being
rounded up into a positive number. Research on real prices lives in ``app/research``.
"""

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Protocol

from app.domain.schemas import MarketCandle

FEE_BPS = 2.0
SLIPPAGE_BPS = 1.0
ALLOCATION = 0.95
WARMUP_BARS = 20

_FEE = FEE_BPS / 10_000
_SLIPPAGE = SLIPPAGE_BPS / 10_000


@dataclass(frozen=True)
class Series:
    """Price series plus the indicator arrays the rules read."""

    candles: list[MarketCandle]
    ema_fast: list[float]
    ema_slow: list[float]
    rsi: list[float]
    atr: list[float]
    sma: list[float]

    @property
    def closes(self) -> list[float]:
        return [candle.close for candle in self.candles]


@dataclass(frozen=True)
class Trade:
    side: str
    entry_index: int
    entry_price: float
    exit_index: int
    exit_price: float
    quantity: float
    pnl: float
    exit_reason: str


@dataclass(frozen=True)
class BacktestOutcome:
    net_return_percent: float
    win_rate: float
    max_drawdown_percent: float
    trades_count: int
    equity_curve: list[tuple[datetime, float]]
    trades: list[Trade]


@dataclass
class _Position:
    side: str
    entry_price: float
    quantity: float
    stop: float
    target: float
    entry_index: int
    entry_fee: float


class Strategy(Protocol):
    def entry(self, series: Series, index: int) -> str | None: ...

    def exit_rule(self, series: Series, index: int, position: _Position, bars: int) -> bool: ...

    @property
    def stop_atr(self) -> float: ...

    @property
    def target_atr(self) -> float: ...


class TrendPullback:
    """Buy the resumption of an uptrend after a pullback; mirror for downtrends."""

    stop_atr = 1.5
    target_atr = 3.0
    max_bars = 12

    def entry(self, series: Series, index: int) -> str | None:
        close = series.closes[index]
        fast = series.ema_fast[index]
        slow = series.ema_slow[index]
        previous_close = series.closes[index - 1]
        previous_fast = series.ema_fast[index - 1]
        rsi = series.rsi[index]
        # Trend up (fast above slow) and price reclaiming the fast EMA after a dip.
        if fast > slow and close > fast and previous_close <= previous_fast and 45 <= rsi <= 65:
            return "LONG"
        if fast < slow and close < fast and previous_close >= previous_fast and 35 <= rsi <= 55:
            return "SHORT"
        return None

    def exit_rule(self, series: Series, index: int, position: _Position, bars: int) -> bool:
        if bars >= self.max_bars:
            return True
        if position.side == "LONG":
            return series.ema_fast[index] < series.ema_slow[index]
        return series.ema_fast[index] > series.ema_slow[index]


class RangeReversion:
    """Fade moves that stretch one ATR away from a 20-period mean."""

    stop_atr = 1.5
    target_atr = 1.5

    def entry(self, series: Series, index: int) -> str | None:
        close = series.closes[index]
        band = series.atr[index] * 0.6
        if close < series.sma[index] - band and series.rsi[index] < 40:
            return "LONG"
        if close > series.sma[index] + band and series.rsi[index] > 60:
            return "SHORT"
        return None

    def exit_rule(self, series: Series, index: int, position: _Position, bars: int) -> bool:
        close = series.closes[index]
        if position.side == "LONG":
            return close >= series.sma[index] or series.rsi[index] > 50
        return close <= series.sma[index] or series.rsi[index] < 50


class VolatilityBreakout:
    """Enter on a break of the prior ten-bar range, leave when the move stalls."""

    stop_atr = 2.0
    target_atr = 4.0
    max_bars = 6

    def entry(self, series: Series, index: int) -> str | None:
        window = series.candles[index - 10 : index]
        if not window:
            return None
        close = series.closes[index]
        if close > max(candle.high for candle in window):
            return "LONG"
        if close < min(candle.low for candle in window):
            return "SHORT"
        return None

    def exit_rule(self, series: Series, index: int, position: _Position, bars: int) -> bool:
        if bars >= self.max_bars:
            return True
        if position.side == "LONG":
            return series.ema_fast[index] < series.ema_slow[index]
        return series.ema_fast[index] > series.ema_slow[index]


STRATEGIES: dict[str, Strategy] = {
    "trend-pullback": TrendPullback(),
    "range-reversion": RangeReversion(),
    "volatility-breakout": VolatilityBreakout(),
}


# --------------------------------------------------------------- series maths


def _ema_series(values: list[float], period: int) -> list[float]:
    multiplier = 2 / (period + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(value * multiplier + result[-1] * (1 - multiplier))
    return result


def _rsi_series(closes: list[float], period: int = 14) -> list[float]:
    result = [50.0] * len(closes)
    average_gain = average_loss = 0.0
    for index in range(1, len(closes)):
        delta = closes[index] - closes[index - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        if index <= period:
            average_gain += gain / period
            average_loss += loss / period
        else:
            average_gain = (average_gain * (period - 1) + gain) / period
            average_loss = (average_loss * (period - 1) + loss) / period
        if average_gain == 0 and average_loss == 0:
            result[index] = 50.0
        elif average_loss == 0:
            result[index] = 100.0
        else:
            result[index] = 100 - 100 / (1 + average_gain / average_loss)
    return result


def _atr_series(candles: list[MarketCandle], period: int = 14) -> list[float]:
    true_ranges = [0.0]
    for previous, current in pairwise(candles):
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    floor = candles[0].close * 0.001
    result: list[float] = []
    smoothed = true_ranges[0]
    for index, true_range in enumerate(true_ranges):
        if index == 0:
            smoothed = true_range
        elif index <= period:
            smoothed = (smoothed * index + true_range) / (index + 1)
        else:
            smoothed = (smoothed * (period - 1) + true_range) / period
        result.append(max(smoothed, floor))
    return result


def _sma_series(closes: list[float], period: int = 20) -> list[float]:
    result: list[float] = []
    for index in range(len(closes)):
        window = closes[max(0, index - period + 1) : index + 1]
        result.append(sum(window) / len(window))
    return result


def build_series(candles: list[MarketCandle]) -> Series:
    closes = [candle.close for candle in candles]
    return Series(
        candles=candles,
        ema_fast=_ema_series(closes, 20),
        ema_slow=_ema_series(closes, 50),
        rsi=_rsi_series(closes),
        atr=_atr_series(candles),
        sma=_sma_series(closes),
    )


# -------------------------------------------------------------------- engine


def _fill(price: float, side: str, opening: bool) -> float:
    """Slippage always works against the trader."""
    long_side = side == "LONG"
    if opening:
        return price * (1 + _SLIPPAGE) if long_side else price * (1 - _SLIPPAGE)
    return price * (1 - _SLIPPAGE) if long_side else price * (1 + _SLIPPAGE)


def run_backtest(
    strategy_id: str,
    candles: list[MarketCandle],
    starting_capital: float,
) -> BacktestOutcome:
    strategy = STRATEGIES[strategy_id]
    series = build_series(candles)

    cash = starting_capital
    position: _Position | None = None
    trades: list[Trade] = []
    curve: list[tuple[datetime, float]] = []
    peak = starting_capital
    max_drawdown = 0.0

    for index, candle in enumerate(candles):
        if position is not None:
            exit_price: float | None = None
            reason = ""
            if position.side == "LONG":
                if candle.low <= position.stop:
                    exit_price, reason = position.stop, "stop"
                elif candle.high >= position.target:
                    exit_price, reason = position.target, "target"
            else:
                if candle.high >= position.stop:
                    exit_price, reason = position.stop, "stop"
                elif candle.low <= position.target:
                    exit_price, reason = position.target, "target"

            bars = index - position.entry_index
            if exit_price is None and strategy.exit_rule(series, index, position, bars):
                exit_price, reason = candle.close, "rule"

            if exit_price is not None:
                fill = _fill(exit_price, position.side, opening=False)
                gross = (
                    position.quantity * (fill - position.entry_price)
                    if position.side == "LONG"
                    else position.quantity * (position.entry_price - fill)
                )
                exit_fee = position.quantity * fill * _FEE
                cash += gross - exit_fee
                trades.append(
                    Trade(
                        side=position.side,
                        entry_index=position.entry_index,
                        entry_price=round(position.entry_price, 5),
                        exit_index=index,
                        exit_price=round(fill, 5),
                        quantity=position.quantity,
                        pnl=round(gross - position.entry_fee - exit_fee, 2),
                        exit_reason=reason,
                    )
                )
                position = None

        if position is None and index >= WARMUP_BARS:
            side = strategy.entry(series, index)
            if side is not None:
                fill = _fill(candle.close, side, opening=True)
                quantity = cash * ALLOCATION / fill
                entry_fee = quantity * fill * _FEE
                cash -= entry_fee
                atr = series.atr[index]
                if side == "LONG":
                    stop = fill - strategy.stop_atr * atr
                    target = fill + strategy.target_atr * atr
                else:
                    stop = fill + strategy.stop_atr * atr
                    target = fill - strategy.target_atr * atr
                position = _Position(side, fill, quantity, stop, target, index, entry_fee)

        unrealized = 0.0
        if position is not None:
            unrealized = (
                position.quantity * (candle.close - position.entry_price)
                if position.side == "LONG"
                else position.quantity * (position.entry_price - candle.close)
            )
        marked = cash + unrealized
        curve.append((candle.timestamp, round(marked, 2)))
        peak = max(peak, marked)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - marked) / peak)

    final_equity = curve[-1][1] if curve else starting_capital
    net_return = (final_equity / starting_capital - 1) * 100 if starting_capital else 0.0
    wins = sum(1 for trade in trades if trade.pnl > 0)
    win_rate = wins / len(trades) * 100 if trades else 0.0

    return BacktestOutcome(
        net_return_percent=round(net_return, 2),
        win_rate=round(win_rate, 1),
        max_drawdown_percent=round(max_drawdown * 100, 2),
        trades_count=len(trades),
        equity_curve=curve,
        trades=trades,
    )
