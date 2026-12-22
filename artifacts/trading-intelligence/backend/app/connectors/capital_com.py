"""Read-only EUR/USD prices from a Capital.com *demo* account (CandleSource port).

API reference: https://open-api.capital.com/

Boundaries, enforced here and in tests/test_capital_com.py:
- the host is fixed to the demo environment and cannot be configured;
- only two calls exist: open a session, and read historical prices. There is no code for
  positions, orders or transfers;
- redirects are refused, so credentials are never forwarded to another host;
- any failure raises ``MarketDataUnavailable``. Callers must not fall back to simulated prices.
"""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from pydantic import SecretStr

from app.domain.ports import MarketDataUnavailable
from app.domain.schemas import MarketCandle

BASE_URL = "https://demo-api-capital.backend-capital.com/api/v1"
# Our symbol -> Capital.com epic.
EPICS = {"EURUSD": "EURUSD"}
BAR = timedelta(minutes=15)
MAX_BARS = 1000  # documented maximum of the prices endpoint
TIMEOUT_SECONDS = 10

# (method, url, headers, json body) -> (status, response headers, response body)
Transport = Callable[
    [str, str, Mapping[str, str], dict | None], tuple[int, Mapping[str, str], bytes]
]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _http(
    method: str, url: str, headers: Mapping[str, str], body: dict | None
) -> tuple[int, Mapping[str, str], bytes]:
    request = urllib.request.Request(
        url,
        method=method,
        headers={"Content-Type": "application/json", **headers},
        data=json.dumps(body).encode() if body is not None else None,
    )
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, error.read()


class CapitalComCandleSource:
    def __init__(
        self,
        api_key: SecretStr,
        identifier: SecretStr,
        password: SecretStr,
        transport: Transport = _http,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._api_key = api_key
        self._identifier = identifier
        self._password = password
        self._transport = transport
        self._clock = clock
        self._tokens: dict[str, str] | None = None
        self._lock = threading.Lock()  # FastAPI runs sync routes in a thread pool

    def get_candles(self, symbol: str, count: int) -> list[MarketCandle]:
        """The newest ``count`` *closed* 15m bid candles, oldest first."""
        epic = EPICS[symbol.upper()]
        # One extra bar, because the newest one is normally still forming and is dropped.
        query = urlencode({"resolution": "MINUTE_15", "max": min(count + 1, MAX_BARS)})
        with self._lock:
            payload = self._get(f"/prices/{epic}?{query}")
        return self._parse(payload)[-count:]

    def _get(self, path: str) -> dict:
        if self._tokens is None:
            self._tokens = self._login()
        status, _, body = self._call("GET", path, self._tokens, None)
        if status == 401:  # sessions expire after 10 minutes without use
            self._tokens = None
            self._tokens = self._login()
            status, _, body = self._call("GET", path, self._tokens, None)
        if status != 200:
            raise MarketDataUnavailable(f"Capital.com prices request failed (HTTP {status}).")
        try:
            return json.loads(body)
        except ValueError as error:
            raise MarketDataUnavailable("Capital.com returned unreadable data.") from error

    def _login(self) -> dict[str, str]:
        status, headers, _ = self._call(
            "POST",
            "/session",
            {"X-CAP-API-KEY": self._api_key.get_secret_value()},
            {
                "identifier": self._identifier.get_secret_value(),
                "password": self._password.get_secret_value(),
            },
        )
        cst, token = headers.get("CST"), headers.get("X-SECURITY-TOKEN")
        if status != 200 or not cst or not token:
            # The response body is deliberately not repeated: it may echo account details.
            raise MarketDataUnavailable(f"Capital.com demo login failed (HTTP {status}).")
        return {"CST": cst, "X-SECURITY-TOKEN": token}

    def _call(
        self, method: str, path: str, headers: Mapping[str, str], body: dict | None
    ) -> tuple[int, Mapping[str, str], bytes]:
        try:
            return self._transport(method, BASE_URL + path, headers, body)
        except OSError as error:  # URLError, timeouts, connection resets
            raise MarketDataUnavailable("Capital.com could not be reached.") from error

    def _parse(self, payload: dict) -> list[MarketCandle]:
        now = self._clock()
        by_ts: dict[datetime, MarketCandle] = {}
        try:
            for row in payload["prices"]:
                ts = datetime.fromisoformat(row["snapshotTimeUTC"].replace("Z", "+00:00"))
                ts = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
                if ts + BAR > now:
                    continue  # still forming
                o, h, lo, c = (
                    float(row[key]["bid"])
                    for key in ("openPrice", "highPrice", "lowPrice", "closePrice")
                )
                if not (0 < lo <= min(o, c) and max(o, c) <= h):
                    raise ValueError("inconsistent OHLC")
                by_ts[ts] = MarketCandle(timestamp=ts, open=o, high=h, low=lo, close=c)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise MarketDataUnavailable("Capital.com sent prices in an unexpected form.") from error
        if not by_ts:
            raise MarketDataUnavailable("Capital.com returned no closed 15m candles.")
        return [by_ts[ts] for ts in sorted(by_ts)]
