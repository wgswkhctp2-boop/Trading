from datetime import UTC, datetime, timedelta

import pytest

from app.domain.schemas import AccountState, MarketCandle, RiskSettings
from app.services.demo_trading import demo_trading_service

T0 = datetime(2026, 1, 5, 14, 0, tzinfo=UTC)


def make_candles(closes, start=T0, spread=0.001):
    """Build a continuous 15m series from closes (open = previous close)."""
    out = []
    prev = closes[0]
    for i, close in enumerate(closes):
        hi = max(prev, close) * (1 + spread)
        lo = min(prev, close) * (1 - spread)
        out.append(
            MarketCandle(
                timestamp=start + timedelta(minutes=15 * i), open=prev, high=hi, low=lo, close=close
            )
        )
        prev = close
    return out


@pytest.fixture
def demo_candles():
    return demo_trading_service.get_candles("SPX", 300)


@pytest.fixture
def account():
    return AccountState(
        currency="USD", equity=100_000.0, dayPnlPercent=0.0, openRiskPercent=0.0, openPositions=0
    )


@pytest.fixture
def risk_settings():
    return RiskSettings(
        riskPerTradePercent=0.5,
        dailyLossLimitPercent=2.0,
        maxDrawdownPercent=8.0,
        maxOpenPositions=4,
    )
