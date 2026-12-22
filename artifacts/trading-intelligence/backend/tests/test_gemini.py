"""Gemini public prices: parsing, retries, rate limits and the read-only boundary."""

import io
import json
import urllib.error
from datetime import UTC, datetime
from decimal import Decimal as D
from email.message import Message

import pytest

from app.connectors.gemini import GeminiPublicProvider
from app.domain.ports import MarketDataUnavailable

S = "BTCUSD"
BOOK = {
    "bids": [{"price": "45317.19", "amount": "1", "timestamp": "1797916959"}],
    "asks": [{"price": "45395.16", "amount": "1", "timestamp": "1797916958"}],
}
TRADES = [{"timestampms": 1797916958083, "price": "45358"}]


def http_error(code, retry_after=None):
    headers = Message()
    if retry_after:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://api.gemini.com", code, "x", headers, io.BytesIO())


def make(*responses):
    queue, sleeps, urls = list(responses), [], []

    def opener(request, timeout):
        assert request.get_method() == "GET" and timeout == 5
        urls.append(request.full_url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return io.BytesIO(item if isinstance(item, bytes) else json.dumps(item).encode())

    provider = GeminiPublicProvider(opener=opener, sleep=sleeps.append, min_request_interval=0)
    return provider, sleeps, urls


def test_gemini_quote_uses_older_book_timestamp():
    provider, _, urls = make(TRADES, BOOK)
    quote = provider.get_quote(S)
    assert (quote.bid, quote.ask, quote.last) == (D("45317.19"), D("45395.16"), D("45358"))
    assert quote.time == datetime.fromtimestamp(1797916958, UTC)
    assert "/v1/book/btcusd" in urls[-1]


def test_gemini_candles_are_sorted_and_closed():
    rows = b"[[1800000,3,4,2,3,1],[900000,2,3,1,3,1],[0,1,2,1,2,1]]"
    provider = GeminiPublicProvider(
        opener=lambda *a, **k: io.BytesIO(rows),
        min_request_interval=0,
        clock=lambda: datetime.fromtimestamp(1800 + 899, UTC),
    )
    candles = provider.get_candles(S, 10)
    assert [c.timestamp.minute for c in candles] == [0, 15]  # 00:30 is still forming
    assert provider.get_candles(S, 1) == candles[-1:]


@pytest.mark.parametrize(
    "bad", [b"[]", b"[[0,1]]", b"[[0,5,4,3,5,1]]", b"[[0,NaN,1,1,1,1]]", b"{}"]
)
def test_gemini_bad_candles(bad):
    with pytest.raises(MarketDataUnavailable):
        make(bad)[0].get_candles(S)


def test_gemini_retries_with_growing_delay():
    provider, sleeps, _ = make(
        TimeoutError(), http_error(503), urllib.error.URLError("x"), TRADES, BOOK
    )
    provider.get_quote(S)
    assert sleeps == [0.5, 1, 2]


def test_gemini_gives_up():
    provider, sleeps, urls = make(*[http_error(500)] * 4)
    with pytest.raises(MarketDataUnavailable):
        provider.get_quote(S)
    assert len(urls) == 4 and len(sleeps) == 3


def test_gemini_rate_limit():
    provider, sleeps, _ = make(http_error(429, "7"), TRADES, BOOK)
    provider.get_quote(S)
    assert sleeps == [7]
    provider, sleeps, urls = make(http_error(429, "600"))
    with pytest.raises(MarketDataUnavailable):
        provider.get_quote(S)
    assert not sleeps and len(urls) == 1


def test_gemini_throttles_requests():
    now, sleeps = [0.0], []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    replies = [TRADES, BOOK]
    provider = GeminiPublicProvider(
        opener=lambda *a, **k: io.BytesIO(json.dumps(replies.pop(0)).encode()),
        sleep=sleep,
        monotonic=lambda: now[0],
    )
    provider.get_quote(S)
    assert sleeps == [0.5]


@pytest.mark.parametrize("bad", [b"<html>", {"bids": [], "asks": []}, {"result": "error"}])
def test_gemini_bad_response(bad):
    provider, _, _ = make(TRADES, bad)
    with pytest.raises(MarketDataUnavailable):
        provider.get_quote(S)


def test_gemini_does_not_retry_client_error_and_checks_arguments():
    provider, sleeps, _ = make(http_error(400))
    with pytest.raises(MarketDataUnavailable):
        provider.get_quote(S)
    assert not sleeps
    with pytest.raises(KeyError):
        provider.get_quote("EURUSD")
    with pytest.raises(ValueError):
        provider.get_candles(S, interval="7m")
