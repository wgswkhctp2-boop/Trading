"""Capital.com demo prices: session handling, parsing, wiring and the read-only boundary.

No network: a fake transport answers in the documented response format.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.connectors import capital_com
from app.connectors.capital_com import BASE_URL, CapitalComCandleSource
from app.core.settings import Settings
from app.domain.ports import MarketDataUnavailable
from app.main import app
from app.services import pipeline

# A Wednesday, one minute after a bar closed.
NOW = datetime(2026, 3, 4, 14, 1, tzinfo=UTC)


def price_rows(newest_open, bars=302):
    rows = []
    for i in range(bars):
        ts = newest_open - timedelta(minutes=15 * (bars - 1 - i))
        o = 1.10 + (i % 7) * 0.0001
        c = 1.10 + ((i + 1) % 7) * 0.0001

        def quote(bid):
            return {"bid": round(bid, 5), "ask": round(bid + 0.00007, 5)}

        rows.append(
            {
                "snapshotTime": f"{ts + timedelta(hours=1):%Y-%m-%dT%H:%M:%S}",
                "snapshotTimeUTC": f"{ts:%Y-%m-%dT%H:%M:%S}",
                "openPrice": quote(o),
                "closePrice": quote(c),
                "highPrice": quote(max(o, c) + 0.0002),
                "lowPrice": quote(min(o, c) - 0.0002),
                "lastTradedVolume": 100,
            }
        )
    return rows


class FakeCapital:
    def __init__(self, rows=None, login_status=200, price_statuses=()):
        self.rows = price_rows(NOW.replace(minute=0)) if rows is None else rows
        self.login_status = login_status
        self.price_statuses = list(price_statuses)
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers), body))
        if url.endswith("/session"):
            n = sum(1 for c in self.calls if c[1].endswith("/session"))
            return self.login_status, {"CST": f"cst{n}", "X-SECURITY-TOKEN": f"tok{n}"}, b"{}"
        status = self.price_statuses.pop(0) if self.price_statuses else 200
        return status, {}, json.dumps({"prices": self.rows}).encode()


def source(fake, now=NOW):
    return CapitalComCandleSource(
        SecretStr("the-key"), SecretStr("me@example.com"), SecretStr("the-pass"), fake, lambda: now
    )


def test_returns_closed_bid_candles_in_order():
    fake = FakeCapital()
    fake.rows.reverse()  # the docs do not promise an order
    candles = source(fake).get_candles("eurusd", 300)
    assert len(candles) == 300
    assert [c.timestamp for c in candles] == sorted(c.timestamp for c in candles)
    # The 14:00 bar is still forming at 14:01.
    assert candles[-1].timestamp == datetime(2026, 3, 4, 13, 45, tzinfo=UTC)
    bar = next(r for r in fake.rows if r["snapshotTimeUTC"] == "2026-03-04T13:45:00")
    assert candles[-1].close == bar["closePrice"]["bid"]


def test_session_is_reused_and_renewed_once_after_expiry():
    fake = FakeCapital(price_statuses=[200, 401, 200])
    src = source(fake)
    src.get_candles("EURUSD", 10)
    src.get_candles("EURUSD", 10)
    logins = [c for c in fake.calls if c[1].endswith("/session")]
    assert len(logins) == 2
    assert fake.calls[-1][2] == {"CST": "cst2", "X-SECURITY-TOKEN": "tok2"}


def test_failures_raise_without_leaking_credentials():
    def unreachable(*_):
        raise TimeoutError("timed out")

    for transport in (
        FakeCapital(login_status=401),
        FakeCapital(price_statuses=[500]),
        FakeCapital(price_statuses=[401, 401]),
        FakeCapital(rows=[]),
        FakeCapital(rows=[{"snapshotTimeUTC": "2026-03-04T13:45:00"}]),
        unreachable,
    ):
        with pytest.raises(MarketDataUnavailable) as caught:
            source(transport).get_candles("EURUSD", 10)
        assert not any(s in str(caught.value) for s in ("the-key", "the-pass", "me@example.com"))


def test_only_demo_host_and_read_only_calls():
    fake = FakeCapital()
    source(fake).get_candles("EURUSD", 10)
    assert BASE_URL.startswith("https://demo-api-capital.")
    assert all(url.startswith(BASE_URL) for _, url, _, _ in fake.calls)
    assert [(m, u.removeprefix(BASE_URL).split("?")[0]) for m, u, _, _ in fake.calls] == [
        ("POST", "/session"),
        ("GET", "/prices/EURUSD"),
    ]
    public = {n for n in dir(CapitalComCandleSource) if not n.startswith("_")}
    assert public == {"get_candles"}


def test_redirects_are_refused():
    handler = capital_com._NoRedirect()
    assert handler.redirect_request(None, None, 302, "", {}, "https://elsewhere.example") is None


def live(fake, now=NOW):
    return pipeline.build_live_price_pipeline(source(fake, now), clock=lambda: now)


def test_live_cycle_is_labelled_and_execution_stays_simulated():
    run = live(FakeCapital()).run("EURUSD")
    assert run.dataLabel == "LIVE_PRICES" and run.mode == "DEMO"
    assert {s.dataLabel for s in run.signals} == {"LIVE_PRICES"}
    assert {s.dataQuality for s in run.signals} == {"OK"}
    assert run.execution is None or run.execution.dataLabel == "SIMULATED"


def test_weekend_prices_are_stale_and_hold():
    friday_close = datetime(2026, 3, 6, 21, 45, tzinfo=UTC)
    run = live(FakeCapital(price_rows(friday_close)), datetime(2026, 3, 7, 12, 0, tzinfo=UTC)).run(
        "EURUSD"
    )
    assert {s.dataQuality for s in run.signals} == {"STALE"}
    assert run.decision.action == "HOLD" and not run.verdict.approved


def test_http_503_instead_of_simulated_fallback(monkeypatch):
    client = TestClient(app)
    broken = live(FakeCapital(login_status=401))
    monkeypatch.setitem(pipeline.live_pipelines, "EURUSD", broken)
    response = client.post("/api/trading/pipeline/run", json={"symbol": "eurusd"})
    assert response.status_code == 503 and "candles" not in response.text
    other = client.post("/api/trading/pipeline/run", json={"symbol": "SPX"})
    assert other.status_code == 200 and other.json()["dataLabel"] == "SIMULATED"


def test_settings_need_all_credentials_and_hide_them(monkeypatch):
    for name in ("CAPITAL_API_KEY", "CAPITAL_IDENTIFIER", "CAPITAL_API_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MARKET_DATA_SOURCE", "capital")
    monkeypatch.setenv("CAPITAL_API_KEY", "the-key")
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)
    assert "CAPITAL_IDENTIFIER" in str(caught.value)
    assert "the-key" not in str(caught.value)
    monkeypatch.setenv("CAPITAL_IDENTIFIER", "me")
    monkeypatch.setenv("CAPITAL_API_PASSWORD", "pw")
    configured = Settings(_env_file=None)
    assert "the-key" not in repr(configured)
    assert set(pipeline.build_live_pipelines(configured, None)) == {"EURUSD"}
    monkeypatch.setenv("MARKET_DATA_SOURCE", "demo")
    assert pipeline.build_live_pipelines(Settings(_env_file=None), None) == {}
