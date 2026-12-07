"""Deterministic technical indicators computed from generated demo candles.

Every value here is derived from the candle series, so agent rationales can cite
numbers a reader can verify against ``/api/trading/market``.
"""

from dataclasses import dataclass

from app.domain.schemas import MarketCandle, MarketIndicator

_MIN_ATR_FRACTION = 0.001


@dataclass(frozen=True)
class IndicatorSet:
    ema20: float
    ema50: float
    rsi14: float
    atr14: float
    atr_percent: float
    volume_ratio: float
    close: float

    def as_api(self) -> list[MarketIndicator]:
        return [
            MarketIndicator(name="EMA 20", value=round(self.ema20, 5), unit="price"),
            MarketIndicator(name="EMA 50", value=round(self.ema50, 5), unit="price"),
            MarketIndicator(name="RSI 14", value=round(self.rsi14, 1), unit="index"),
            MarketIndicator(name="ATR 14", value=round(self.atr14, 5), unit="price"),
            MarketIndicator(name="ATR %", value=round(self.atr_percent, 2), unit="percent"),
        ]


def _ema(values: list[float], period: int) -> float:
    multiplier = 2 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = value * multiplier + result * (1 - multiplier)
    return result


def _wilder(values: list[float], period: int) -> float:
    """Wilder smoothing, used by RSI and ATR."""
    if not values:
        return 0.0
    if len(values) <= period:
        return sum(values) / len(values)
    smoothed = sum(values[:period]) / period
    for value in values[period:]:
        smoothed = (smoothed * (period - 1) + value) / period
    return smoothed


def _rsi(closes: list[float], period: int = 14) -> float:
    gains: list[float] = []
    losses: list[float] = []
    for previous, current in zip(closes, closes[1:]):
        delta = current - previous
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
    average_gain = _wilder(gains, period)
    average_loss = _wilder(losses, period)
    if average_gain == 0 and average_loss == 0:
        return 50.0
    if average_loss == 0:
        return 100.0
    relative_strength = average_gain / average_loss
    return 100 - 100 / (1 + relative_strength)


def _true_ranges(candles: list[MarketCandle]) -> list[float]:
    ranges: list[float] = []
    for previous, current in zip(candles, candles[1:]):
        ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    return ranges


def compute_indicators(candles: list[MarketCandle]) -> IndicatorSet:
    closes = [candle.close for candle in candles]
    close = closes[-1]
    # A zero ATR would break every ratio below; fall back to a fraction of price.
    atr_floor = close * _MIN_ATR_FRACTION
    atr14 = max(_wilder(_true_ranges(candles), 14), atr_floor)
    recent_atr = max(_wilder(_true_ranges(candles[-12:]), 6), atr_floor)
    return IndicatorSet(
        ema20=_ema(closes[-20:] if len(closes) >= 20 else closes, 20),
        ema50=_ema(closes[-50:] if len(closes) >= 50 else closes, 50),
        rsi14=_rsi(closes),
        atr14=atr14,
        atr_percent=atr14 / close * 100 if close else 0.0,
        volume_ratio=recent_atr / atr14,
        close=close,
    )
