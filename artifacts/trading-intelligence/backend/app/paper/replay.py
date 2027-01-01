"""Replays candles (15m by default) as if they were live."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal

from app.analytics.context import BAR_INTERVAL
from app.domain.ports import MarketDataUnavailable
from app.domain.quotes import Quote
from app.domain.schemas import MarketCandle
from app.paper.models import Bar


class ReplayProvider:
    """QuoteProvider and CandleSource ports. Only closed candles are visible: no look-ahead."""

    def __init__(
        self,
        symbol: str,
        candles: Sequence[MarketCandle],
        spread_rate: Decimal = Decimal("0.0005"),
        interval: timedelta = BAR_INTERVAL,
    ) -> None:
        if not candles:
            raise ValueError("no candles to replay")
        if not 0 <= spread_rate < 1:
            raise ValueError("spread_rate must be in [0, 1)")
        if any(b.timestamp <= a.timestamp for a, b in zip(candles, candles[1:], strict=False)):
            raise ValueError("candles must be in ascending order without duplicates")
        self.symbol = symbol.upper()
        self._candles = list(candles)
        self._half_spread = spread_rate / 2
        self._interval = interval
        self._index = -1

    def advance(self) -> bool:
        """Close the next candle. False when the data has ended."""
        if self._index + 1 >= len(self._candles):
            return False
        self._index += 1
        return True

    def now(self) -> datetime:
        """The simulation clock: the close of the current candle."""
        if self._index < 0:
            return self._candles[0].timestamp
        return self._candles[self._index].timestamp + self._interval

    def get_quote(self, symbol: str) -> Quote:
        return self.current_bar(symbol).close

    def current_bar(self, symbol: str) -> Bar:
        self._check(symbol)
        if self._index < 0:
            raise MarketDataUnavailable("The replay has not started.")
        c = self._candles[self._index]
        return Bar(*(self._quote(price) for price in (c.open, c.high, c.low, c.close)))

    def get_candles(self, symbol: str, count: int) -> list[MarketCandle]:
        self._check(symbol)
        return self._candles[max(0, self._index + 1 - count) : self._index + 1]

    def _quote(self, value: float) -> Quote:
        price = Decimal(str(value))
        return Quote(
            symbol=self.symbol,
            bid=price * (1 - self._half_spread),
            ask=price * (1 + self._half_spread),
            last=price,
            time=self.now(),
        )

    def _check(self, symbol: str) -> None:
        if symbol.upper() != self.symbol:
            raise KeyError(symbol)
