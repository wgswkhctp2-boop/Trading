"""Run the strategy on a paper account. Not reachable over HTTP; sends no real orders.

    python -m app.paper.run                       # live BTC/USD prices, stop with Ctrl+C
    python -m app.paper.run --csv data/BTCUSD.csv # replay history

The account lives in memory; the summary printed at the end is its only record.
"""

import argparse
import csv
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from app.connectors.gemini import SYMBOLS, GeminiPublicProvider
from app.data.csv_candles import CsvFormatError, load_csv
from app.domain.ports import MarketDataUnavailable
from app.paper.broker import PaperBroker
from app.paper.models import BrokerConfig
from app.paper.replay import ReplayProvider
from app.paper.session import build_paper_pipeline, close_expired
from app.services.demo_trading import demo_trading_service
from app.services.pipeline import TradingPipeline

logger = logging.getLogger(__name__)


def replay(provider: ReplayProvider, broker: PaperBroker, pipeline: TradingPipeline) -> None:
    while provider.advance():
        broker.process_bar(provider.symbol, provider.current_bar(provider.symbol))
        close_expired(broker, provider.now())
        pipeline.run(provider.symbol)


class LiveSession:
    """Checks exits on every step and runs one cycle after each newly closed 15m bar."""

    def __init__(
        self,
        symbol: str,
        provider: GeminiPublicProvider,
        broker: PaperBroker,
        pipeline: TradingPipeline,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.symbol = symbol
        self._provider = provider
        self._broker = broker
        self._pipeline = pipeline
        self._clock = clock
        self._last_bar: datetime | None = None
        self._last_slot: datetime | None = None

    def step(self) -> None:
        """One pass. A failed price request is logged and retried on the next pass."""
        try:
            if not self._broker.poll(self.symbol):
                logger.warning("stale price; no fills")
            now = self._clock()
            close_expired(self._broker, now)
            slot = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
            if slot == self._last_slot:
                return
            newest = self._provider.get_candles(self.symbol, 1)[-1].timestamp
            if self._last_bar is None:  # start with the next bar, not one that closed long ago
                self._last_bar, self._last_slot = newest, slot
            elif newest > self._last_bar:
                run = self._pipeline.run(self.symbol)
                self._last_bar, self._last_slot = newest, slot
                if run.execution:
                    logger.info("%s", run.execution.note)
        except MarketDataUnavailable as error:
            logger.warning("%s", error)


def summary(broker: PaperBroker) -> dict:
    closed = [p for p in broker.positions if p.net_pnl is not None]
    return {
        "balance": round(float(broker.balance), 2),
        "equity": round(float(broker.equity), 2),
        "trades": len(closed),
        "wins": sum(1 for p in closed if p.net_pnl > 0),
        "fees": round(float(sum(p.entry_fee + (p.exit_fee or 0) for p in broker.positions)), 2),
        "open_positions": len(broker.open_positions),
        "trade_list": [
            {
                "side": p.side.value,
                "quantity": str(p.quantity),
                "opened_at": p.opened_at.isoformat(),
                "closed_at": p.closed_at.isoformat() if p.closed_at else None,
                "entry": round(float(p.entry_price), 5),
                "exit": round(float(p.exit_price), 5) if p.exit_price else None,
                "exit_reason": p.exit_reason.value if p.exit_reason else None,
                "net_pnl": round(float(p.net_pnl), 2) if p.net_pnl is not None else None,
            }
            for p in broker.positions
        ],
    }


def write_trades(broker: PaperBroker, path: str) -> None:
    """Closed trades in the format the app's Trade audit screen reads."""
    with open(path, "w", newline="", encoding="utf-8") as file:
        out = csv.writer(file)
        out.writerow("opened_at closed_at symbol side quantity entry_price exit_price fee".split())
        for p in broker.positions:
            if p.closed_at is not None:
                out.writerow(
                    [
                        p.opened_at.isoformat(),
                        p.closed_at.isoformat(),
                        p.symbol,
                        p.side.value,
                        p.quantity,
                        p.entry_price,
                        p.exit_price,
                        p.entry_fee + p.exit_fee,
                    ]
                )


def _decimal(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"not a number: {text}") from None
    if not value.is_finite():
        raise argparse.ArgumentTypeError(f"not a finite number: {text}")
    return value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbol", default="BTCUSD", type=str.upper)
    parser.add_argument("--csv", help="replay this file instead of live prices")
    parser.add_argument("--tz-offset-hours", type=float, default=0.0)
    parser.add_argument("--calendar", choices=["24x7", "fx"], default="24x7")
    parser.add_argument("--spread", type=_decimal, default=Decimal("0.0005"), help="replay only")
    parser.add_argument("--fee", type=_decimal, default=BrokerConfig.fee_rate, help="per side")
    parser.add_argument("--slippage", type=_decimal, default=BrokerConfig.slippage_rate)
    parser.add_argument("--leverage", type=_decimal, default=Decimal(1))
    parser.add_argument("--poll-seconds", type=float, default=5.0)
    parser.add_argument("--trades-out", help="write closed trades to this CSV file")
    args = parser.parse_args(argv)
    try:
        config = BrokerConfig(fee_rate=args.fee, slippage_rate=args.slippage)
    except ValueError as error:
        parser.error(str(error))
    if not 1 <= args.leverage <= config.max_leverage:
        parser.error(f"--leverage must be between 1 and {config.max_leverage}")
    if args.poll_seconds <= 0:
        parser.error("--poll-seconds must be positive")
    risk = demo_trading_service.get_risk_settings

    if args.csv:
        logging.basicConfig(level=logging.WARNING)
        try:
            candles, _ = load_csv(args.csv, args.tz_offset_hours)
            provider = ReplayProvider(args.symbol, candles, args.spread)
        except (OSError, CsvFormatError, ValueError) as error:
            parser.error(str(error))
        broker = PaperBroker(provider, config, provider.now)
        pipeline = build_paper_pipeline(
            provider,
            broker,
            risk,
            leverage=args.leverage,
            calendar=args.calendar,
            clock=provider.now,
            data_label="SIMULATED",
        )
        replay(provider, broker, pipeline)
    else:
        if args.symbol not in SYMBOLS:
            parser.error(f"live prices exist only for: {', '.join(SYMBOLS)}")
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
        live = GeminiPublicProvider()
        broker = PaperBroker(live, config)
        pipeline = build_paper_pipeline(live, broker, risk, leverage=args.leverage)
        session = LiveSession(args.symbol, live, broker, pipeline)
        logger.info("paper trading %s; Ctrl+C stops and prints the summary", args.symbol)
        try:
            while True:
                session.step()
                time.sleep(args.poll_seconds)
        except KeyboardInterrupt:
            pass
    if args.trades_out:
        write_trades(broker, args.trades_out)
    print(json.dumps(summary(broker), indent=2))


if __name__ == "__main__":
    main()
