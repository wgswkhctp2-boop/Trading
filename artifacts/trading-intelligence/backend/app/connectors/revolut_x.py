"""Read-only Revolut X market data. Uses public endpoints only: no API key, no orders."""

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from threading import Lock
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.domain.errors import MarketDataUnavailable
from app.domain.schemas import MarketCandle, MarketIndicator, MarketSnapshot, TradingCosts

BASE_URL = "https://revx.revolut.com/api/1.0/public"
SYMBOLS = {
    "BTC-USD": ("BTC-USD", "Bitcoin / US Dollar"),
    "BTCUSD": ("BTC-USD", "Bitcoin / US Dollar"),
    "ETH-USD": ("ETH-USD", "Ethereum / US Dollar"),
}
# Application interval -> Revolut X candle length in minutes.
CANDLE_MINUTES = {"1D": 60, "1W": 240, "1M": 1440}
VISIBLE_CANDLES = 48
MIN_CANDLES = 21  # Enough for EMA 20, RSI 14 and ATR 14.

FetchJson = Callable[[str], dict]


def fetch_json(url: str) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "trading-api/0.1"})
    with urlopen(request, timeout=8) as response:  # noqa: S310 - fixed https host
        return json.load(response)


class RevolutXMarketData:
    """Fails closed: bad, missing or stale data raises instead of returning a guess."""

    def __init__(
        self,
        region: str = "EEA",
        maker_fee_percent: float = 0.0,
        taker_fee_percent: float = 0.09,
        fetch: FetchJson = fetch_json,
        cache_seconds: float = 10.0,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._region = region
        self._maker_fee = maker_fee_percent
        self._taker_fee = taker_fee_percent
        self._fetch = fetch
        self._cache_seconds = cache_seconds
        self._now = now
        self._cache: dict[tuple[str, str], tuple[float, MarketSnapshot]] = {}
        self._lock = Lock()  # Public endpoints allow about one request per second.

    def supports(self, symbol: str) -> bool:
        return symbol.upper() in SYMBOLS

    def get_snapshot(self, symbol: str, interval: str) -> MarketSnapshot:
        pair, name = SYMBOLS[symbol.upper()]
        with self._lock:
            cached = self._cache.get((pair, interval))
            if cached and self._now() - cached[0] < self._cache_seconds:
                return cached[1]
            try:
                snapshot = self._load(pair, name, interval)
            except MarketDataUnavailable:
                raise
            except (
                OSError, ValueError, KeyError, TypeError, AttributeError, InvalidOperation
            ) as error:
                raise MarketDataUnavailable("Revolut X request failed") from error
            self._cache[(pair, interval)] = (self._now(), snapshot)
            return snapshot

    def _load(self, pair: str, name: str, interval: str) -> MarketSnapshot:
        minutes = CANDLE_MINUTES[interval]
        candles = self._candles(pair, minutes)
        return MarketSnapshot(
            symbol=pair,
            name=name,
            interval=interval,
            dataLabel="LIVE",
            source="Revolut X",
            candles=candles[-VISIBLE_CANDLES:],
            indicators=indicators(candles),
            costs=self._costs(pair),
        )

    def _candles(self, pair: str, minutes: int) -> list[MarketCandle]:
        query = urlencode({"interval": minutes, "region": self._region})
        rows = self._fetch(f"{BASE_URL}/candles/{pair}?{query}")["data"]
        by_start = {int(row["start"]): row for row in rows}
        candles = []
        for start, row in sorted(by_start.items()):
            o, h, low, c = (positive(row[key]) for key in ("open", "high", "low", "close"))
            if h < max(o, c, low) or low > min(o, c):
                raise MarketDataUnavailable("Revolut X returned an inconsistent candle")
            candles.append(
                MarketCandle(
                    timestamp=datetime.fromtimestamp(start / 1000, UTC),
                    open=float(o), high=float(h), low=float(low), close=float(c),
                )
            )
        if len(candles) < MIN_CANDLES:
            raise MarketDataUnavailable("Revolut X returned too few candles")
        if self._now() - candles[-1].timestamp.timestamp() > 3 * minutes * 60:
            raise MarketDataUnavailable("Revolut X candles are stale")
        return candles

    def _costs(self, pair: str) -> TradingCosts:
        query = urlencode({"symbols": pair, "region": self._region})
        rows = self._fetch(f"{BASE_URL}/tickers?{query}")["data"]
        # The docs show both "BTC-USD" and "BTC/USD" spellings.
        row = next((r for r in rows if r["symbol"].replace("/", "-") == pair), None)
        if row is None:
            raise MarketDataUnavailable("Revolut X returned no ticker")
        bid, ask = positive(row["bid"]), positive(row["ask"])
        if ask < bid:
            raise MarketDataUnavailable("Revolut X returned a crossed quote")
        return TradingCosts(
            bid=float(bid),
            ask=float(ask),
            spreadPercent=round(float((ask - bid) / ((ask + bid) / 2) * 100), 5),
            makerFeePercent=self._maker_fee,
            takerFeePercent=self._taker_fee,
        )


def positive(value: object) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise MarketDataUnavailable("Revolut X returned an invalid price")
    return number


def indicators(candles: list[MarketCandle]) -> list[MarketIndicator]:
    """EMA 20 plus Wilder RSI 14 and ATR 14, over the full downloaded history."""
    ema = candles[0].close
    gains, losses, ranges = [], [], []
    for previous, current in zip(candles, candles[1:], strict=False):
        ema += (current.close - ema) * 2 / 21
        change = current.close - previous.close
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
        ranges.append(
            max(current.high, previous.close) - min(current.low, previous.close)
        )
    gain, loss, atr = wilder(gains), wilder(losses), wilder(ranges)
    if gain == loss == 0:
        rsi = 50.0
    else:
        rsi = 100 * gain / (gain + loss)
    return [
        MarketIndicator(name="EMA 20", value=round(ema, 2), unit="price"),
        MarketIndicator(name="RSI 14", value=round(rsi, 1), unit="index"),
        MarketIndicator(name="ATR 14", value=round(atr, 2), unit="price"),
    ]


def wilder(values: list[float], length: int = 14) -> float:
    average = sum(values[:length]) / length
    for value in values[length:]:
        average += (value - average) / length
    return average
