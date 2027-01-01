"""The mid-term paper strategy on past BTC prices, through the real paper account (offline).

    python -m app.research.trend_replay

Runs app/paper/trend.py day by day, so sizes, costs, the stop and the risk limits are those of
the live paper account. "Per trade" figures compound each trade as if it used all the money.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from app.domain.schemas import MarketCandle
from app.paper.broker import PaperBroker
from app.paper.models import ExitReason
from app.paper.replay import ReplayProvider
from app.paper.trend import AVERAGE_DAYS, DAY, TrendSession
from app.research.binance_history import load, load_days
from app.research.slow_trend import above_average, positions, simulate
from app.services.demo_trading import demo_trading_service

FIRST, LAST = date(2017, 9, 1), date(2026, 12, 30)
PERIODS = {
    "2018-07..2022": (datetime(2018, 7, 2, tzinfo=UTC), datetime(2023, 1, 2, tzinfo=UTC)),
    "2023..2026-12": (datetime(2023, 1, 2, tzinfo=UTC), datetime(2026, 12, 28, tzinfo=UTC)),
}


def replay(candles: list[MarketCandle], start: datetime, end: datetime) -> PaperBroker:
    """Trade from ``start`` to ``end``; what is still open then is closed at that price."""
    provider = ReplayProvider("BTCUSD", candles, Decimal(0), DAY)
    broker = PaperBroker(provider, clock=provider.now)
    session = TrendSession(
        "BTCUSD",
        lambda count: provider.get_candles("BTCUSD", count),
        broker,
        demo_trading_service.get_risk_settings,
        provider.now,
    )
    while provider.advance() and provider.now() <= end:
        if provider.now() < start:
            continue
        broker.process_bar("BTCUSD", provider.current_bar("BTCUSD"))
        if provider.now() < end:
            session.decide()
    for position in broker.open_positions:
        broker.close_position(position.id)
    return broker


def compounded(broker: PaperBroker) -> float:
    total = 1.0
    for p in broker.positions:
        if p.net_pnl is not None:
            total *= 1 + float(p.net_pnl / (p.entry_price * p.quantity))
    return (total - 1) * 100


def main() -> None:
    candles = load("1d", FIRST, date(2026, 11, 30)) + load_days(date(2026, 12, 1), LAST)
    rule = positions(candles, above_average(AVERAGE_DAYS))
    for period, (start, end) in PERIODS.items():
        known = [c for c in candles if c.timestamp < end]
        broker = replay(known, start, end)
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        opens = [candles[i].open for i in index]
        hold = simulate(opens, [1] * (len(index) - 1))
        bare = simulate(opens, [rule[i] for i in index[:-1]])
        stops = sum(p.exit_reason is ExitReason.STOP_LOSS for p in broker.positions)
        wins = sum(p.net_pnl > 0 for p in broker.positions if p.net_pnl is not None)
        print(f"\n{period}")
        for name, r in (("buy and hold", hold), ("rule without the stop", bare)):
            print(f"  {name + ':':23}{r.total_pct:5.0f}%, drawdown {r.max_drawdown_pct:.0f}%")
        print(f"  per trade, with stop:  {compounded(broker):5.0f}%")
        print(
            f"  paper account: {float(broker.equity) - 10_000:+.0f} USD on 10,000, "
            f"{len(broker.positions)} trades, {wins} won, {stops} stopped"
        )


if __name__ == "__main__":
    main()
