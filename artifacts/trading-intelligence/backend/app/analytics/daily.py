"""Four slow trend signals on daily candles, and how many of them agree."""

from collections.abc import Sequence

from app.domain.schemas import MarketCandle

# Every signal is worked out from exactly this many closed days, so that the live account and
# the history test agree. The breakout signal has to remember its state over that time.
HISTORY_DAYS = 300


def votes(candles: Sequence[MarketCandle]) -> dict[str, bool]:
    """True for each signal that says "up". The last candle is the latest closed day."""
    if len(candles) != HISTORY_DAYS:
        raise ValueError(f"exactly {HISTORY_DAYS} daily candles are needed")
    closes = [c.close for c in candles]

    def average(days: int) -> float:
        return sum(closes[-days:]) / days

    return {
        "above 100-day average": closes[-1] > average(100),
        "50 over 200-day average": average(50) > average(200),
        "90-day return": closes[-1] > closes[-91],
        "55/20-day breakout": _breakout(candles),
    }


def _breakout(candles: Sequence[MarketCandle], entry: int = 55, exit_: int = 20) -> bool:
    """On after a close above the 55-day high, off after a close below the 20-day low."""
    up = False
    for i in range(entry, len(candles)):
        close = candles[i].close
        if up:
            up = close >= min(c.low for c in candles[i - exit_ : i])
        else:
            up = close > max(c.high for c in candles[i - entry : i])
    return up


def position(count: int, held: bool, enter: int = 3, leave: int = 1) -> bool:
    """Hold from ``enter`` agreeing signals until only ``leave`` or fewer are left."""
    return count > leave if held else count >= enter
