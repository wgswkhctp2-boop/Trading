"""The mid-term paper strategy on past BTC prices, through the real paper account (offline).

    python -m app.research.trend_replay

Runs app/paper/trend.py day by day, so sizes, costs, the stop and the risk limits are those of
the live paper account.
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


def replay(
    candles: list[MarketCandle], start: datetime, end: datetime, limited: bool
) -> tuple[PaperBroker, float]:
    """The account after trading from ``start`` to ``end``, and its largest drawdown in percent.

    What is still open at the end is closed at that price.
    """
    provider = ReplayProvider("BTCUSD", candles, Decimal(0), DAY)
    broker = PaperBroker(provider, clock=provider.now)
    session = TrendSession(
        "BTCUSD",
        lambda count: provider.get_candles("BTCUSD", count),
        broker,
        demo_trading_service.get_risk_settings if limited else None,
        provider.now,
    )
    drawdown = Decimal(0)
    while provider.advance():
        if provider.now() < start:
            continue
        broker.process_bar("BTCUSD", provider.current_bar("BTCUSD"))
        if provider.now() < end:
            session.decide()
        drawdown = max(drawdown, broker.drawdown_percent)
    for position in broker.open_positions:
        broker.close_position(position.id)
    return broker, float(max(drawdown, broker.drawdown_percent))


def main() -> None:
    candles = load("1d", FIRST, date(2026, 11, 30)) + load_days(date(2026, 12, 1), LAST)
    rule = positions(candles, above_average(AVERAGE_DAYS))
    for period, (start, end) in PERIODS.items():
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        opens = [candles[i].open for i in index]
        print(f"\n{period}")
        for name, held in (
            ("buy and hold", [1] * (len(index) - 1)),
            ("rule without the stop", [rule[i] for i in index[:-1]]),
        ):
            r = simulate(opens, held)
            print(f"  {name:32}{r.total_pct:6.1f}%, drawdown {r.max_drawdown_pct:4.1f}%")
        known = [c for c in candles if c.timestamp < end]
        for name, limited in (("risk agent paused", False), ("risk agent on", True)):
            broker, drawdown = replay(known, start, end, limited)
            done = [p for p in broker.positions if p.net_pnl is not None]
            print(
                f"  {'paper account, ' + name:32}{float(broker.equity) / 100 - 100:6.1f}%, "
                f"drawdown {drawdown:4.1f}%, {len(done)} trades, "
                f"{sum(p.net_pnl > 0 for p in done)} won, "
                f"{sum(p.exit_reason is ExitReason.STOP_LOSS for p in done)} stopped"
            )


if __name__ == "__main__":
    main()
