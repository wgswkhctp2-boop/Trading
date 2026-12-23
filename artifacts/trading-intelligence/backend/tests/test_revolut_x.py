import pytest
from fastapi.testclient import TestClient

from app.api import router as router_module
from app.connectors.revolut_x import RevolutXMarketData
from app.domain.errors import MarketDataUnavailable
from app.main import app

NOW = 1_785_313_433.0


def fake_api(count=60, ask="100.10", age_hours=0, urls=None):
    def fetch(url):
        if urls is not None:
            urls.append(url)
        if "/tickers" in url:
            return {"data": [{"symbol": "BTC/USD", "bid": "100.00", "ask": ask}]}
        start = int((NOW - age_hours * 3600) * 1000)
        rows = [
            {"start": start - i * 3_600_000, "open": str(100 - i * 0.1), "high": "101",
             "low": "90", "close": str(100 - i * 0.1), "volume": "1"}
            for i in range(count)
        ]
        return {"data": rows}  # Newest first: the adapter must sort.

    return fetch


def provider(**kwargs):
    return RevolutXMarketData(fetch=fake_api(**kwargs), now=lambda: NOW)


def test_live_snapshot():
    urls = []
    source = provider(urls=urls)
    result = source.get_snapshot("BTCUSD", "1D")
    assert (result.symbol, result.dataLabel, result.source) == ("BTC-USD", "LIVE", "Revolut X")
    assert len(result.candles) == 48
    assert result.candles[0].timestamp < result.candles[-1].timestamp
    assert result.candles[-1].close == 100
    assert result.costs.makerFeePercent == 0 and result.costs.takerFeePercent == 0.09
    assert result.costs.spreadPercent == pytest.approx(0.09995)
    values = {item.name: item.value for item in result.indicators}
    assert values["RSI 14"] == 100 and values["ATR 14"] == 11
    assert "interval=60" in urls[0] and "region=EEA" in urls[0]
    source.get_snapshot("BTC-USD", "1D")
    assert len(urls) == 2  # Second read came from the cache.


@pytest.mark.parametrize("bad", [{"count": 5}, {"ask": "99"}, {"ask": "NaN"}, {"age_hours": 5}])
def test_bad_data_fails_closed(bad):
    with pytest.raises(MarketDataUnavailable):
        provider(**bad).get_snapshot("BTC-USD", "1D")


@pytest.mark.parametrize("payload", [{}, {"data": None}, [], {"data": [{"start": "x"}]}])
def test_unexpected_payload_fails_closed(payload):
    source = RevolutXMarketData(fetch=lambda _url: payload, now=lambda: NOW)
    with pytest.raises(MarketDataUnavailable):
        source.get_snapshot("BTC-USD", "1D")


def test_api_never_replaces_live_prices_with_simulated(monkeypatch):
    def offline(_url):
        raise OSError("offline")

    monkeypatch.setattr(router_module, "live_market_data", RevolutXMarketData(fetch=offline))
    client = TestClient(app)
    assert client.get("/api/trading/market?symbol=BTC-USD").status_code == 503
    spy = client.get("/api/trading/market?symbol=SPY").json()
    assert spy["dataLabel"] == "SIMULATED" and spy["costs"] is None


def test_api_returns_live_snapshot_and_demo_switch(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(router_module, "live_market_data", provider())
    assert client.get("/api/trading/market?symbol=BTC-USD").json()["dataLabel"] == "LIVE"
    monkeypatch.setattr(router_module, "live_market_data", None)
    assert client.get("/api/trading/market?symbol=BTC-USD").json()["dataLabel"] == "SIMULATED"
