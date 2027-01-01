"""Read-only BTC/USD prices from Gemini's public REST API. No key, no account.

Boundaries, enforced here and in tests/test_gemini.py:
- only GET requests to public market data; there is no code for orders or accounts;
- any failure raises ``MarketDataUnavailable``. Callers must not fall back to simulated prices.
"""

import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any

from app.domain.ports import MarketDataUnavailable
from app.domain.quotes import Quote
from app.domain.schemas import MarketCandle

BASE_URL = "https://api.gemini.com"
SYMBOLS = {"BTCUSD": "btcusd"}
# Intervals with a fixed length, so that a bar still forming can be recognised and dropped.
INTERVALS = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1hr": timedelta(hours=1),
    "4hr": timedelta(hours=4),
    "6hr": timedelta(hours=6),
    "1day": timedelta(days=1),
}


class GeminiPublicProvider:
    """QuoteProvider and CandleSource ports."""

    def __init__(
        self,
        timeout: float = 5.0,
        max_attempts: int = 4,
        backoff: float = 0.5,
        max_wait: float = 30.0,
        min_request_interval: float = 0.5,
        opener: Callable[..., Any] = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._backoff = backoff
        self._max_wait = max_wait
        self._min_interval = min_request_interval
        self._opener = opener
        self._sleep = sleep
        self._monotonic = monotonic
        self._clock = clock
        self._next_request_at = float("-inf")
        self._lock = threading.Lock()

    def get_quote(self, symbol: str) -> Quote:
        market = SYMBOLS[symbol.upper()]
        # The book comes last so that bid/ask are as fresh as possible.
        # /v1/pubticker is not used: its timestamp can be much older than its prices.
        trades = self._get(f"/v1/trades/{market}?limit_trades=1")
        book = self._get(f"/v1/book/{market}?limit_bids=1&limit_asks=1")
        try:
            bid, ask = book["bids"][0], book["asks"][0]
            # Gemini puts its response time here, not the time of the last price change.
            timestamp = min(int(bid["timestamp"]), int(ask["timestamp"]))
            return Quote(
                symbol=symbol.upper(),
                bid=Decimal(bid["price"]),
                ask=Decimal(ask["price"]),
                last=Decimal(trades[0]["price"]),
                time=datetime.fromtimestamp(timestamp, UTC),
            )
        except (LookupError, TypeError, ValueError, ArithmeticError, OSError) as error:
            raise MarketDataUnavailable("Gemini sent a quote in an unexpected form.") from error

    def get_candles(
        self, symbol: str, count: int = 300, interval: str = "15m"
    ) -> list[MarketCandle]:
        """The newest ``count`` *closed* candles, oldest first."""
        market = SYMBOLS[symbol.upper()]
        if interval not in INTERVALS:
            raise ValueError(f"interval must be one of: {', '.join(INTERVALS)}")
        rows = self._get(f"/v2/candles/{market}/{interval}")
        now = self._clock()
        by_ts: dict[datetime, MarketCandle] = {}
        try:
            for row in rows:
                ts = datetime.fromtimestamp(int(row[0]) / 1000, UTC)
                if ts + INTERVALS[interval] > now:
                    continue  # still forming
                o, h, lo, c = (float(value) for value in row[1:5])
                if not (0 < lo <= min(o, c) and max(o, c) <= h < float("inf")):
                    raise ValueError("inconsistent OHLC")
                by_ts[ts] = MarketCandle(timestamp=ts, open=o, high=h, low=lo, close=c)
        except (LookupError, TypeError, ValueError, ArithmeticError, OSError) as error:
            raise MarketDataUnavailable("Gemini sent candles in an unexpected form.") from error
        if not by_ts:
            raise MarketDataUnavailable("Gemini returned no closed candles.")
        return [by_ts[ts] for ts in sorted(by_ts)][-count:]

    def _get(self, path: str) -> Any:
        with self._lock:
            return self._get_with_retries(path)

    def _get_with_retries(self, path: str) -> Any:
        request = urllib.request.Request(BASE_URL + path, headers={"Accept": "application/json"})
        for attempt in range(self._max_attempts):
            wait = min(self._backoff * 2**attempt, self._max_wait)
            self._throttle()
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    body = response.read()
            except urllib.error.HTTPError as error:
                error.close()
                cause: Exception = error
                if error.code == 429:
                    failure = MarketDataUnavailable("Gemini rate limit reached (HTTP 429).")
                    retry_after = _parse_retry_after(error.headers.get("Retry-After"))
                    if retry_after > self._max_wait:
                        raise MarketDataUnavailable(
                            f"Gemini rate limit: asked to wait {retry_after:.0f} s."
                        ) from error
                    wait = max(wait, retry_after)
                elif error.code >= 500:
                    failure = MarketDataUnavailable(f"Gemini server error (HTTP {error.code}).")
                else:
                    raise MarketDataUnavailable(
                        f"Gemini refused the request (HTTP {error.code})."
                    ) from error
            except (OSError, http.client.HTTPException) as error:  # also URLError and timeouts
                failure, cause = MarketDataUnavailable("Gemini could not be reached."), error
            else:
                try:
                    return json.loads(body)
                except ValueError as error:
                    raise MarketDataUnavailable("Gemini returned unreadable data.") from error
            if attempt + 1 == self._max_attempts:
                raise failure from cause
            self._sleep(wait)
        raise AssertionError("unreachable")

    def _throttle(self) -> None:
        delay = self._next_request_at - self._monotonic()
        if delay > 0:
            self._sleep(delay)
        self._next_request_at = self._monotonic() + self._min_interval


def _parse_retry_after(value: str | None) -> float:
    """Seconds or an HTTP date; missing or invalid means 0."""
    if not value:
        return 0.0
    if value.strip().isdecimal():
        return float(value)
    try:
        moment = parsedate_to_datetime(value)
    except ValueError:
        return 0.0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (moment - datetime.now(UTC)).total_seconds())
