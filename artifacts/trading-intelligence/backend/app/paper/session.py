"""Connects the v2 pipeline to the paper account."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal

from app.analytics import AnalyticsSignalSource
from app.analytics.context import BAR_INTERVAL, MarketCalendar
from app.decision.engine import RuleDecisionEngine
from app.decision.exits import MAX_HOLD_BARS, STOP_ATR, TARGET_R
from app.decision.risk_gate import HardRiskGate
from app.domain.ports import CandleSource
from app.domain.schemas import (
    Decision,
    ExecutionReport,
    PriceDataLabel,
    RegimeMap,
    RiskSettings,
    Verdict,
)
from app.paper.broker import OrderRejected, PaperBroker
from app.paper.models import ExitReason, Side
from app.services.pipeline import TradingPipeline

logger = logging.getLogger(__name__)

MAX_HOLD = BAR_INTERVAL * MAX_HOLD_BARS


class PaperSink:
    """ExecutionSink port: turns an approved decision into a simulated position.

    The stop and target follow the backtest (app/decision/exits.py). The quantity is set so
    that a stopped trade loses the approved amount *including* fees and slippage. Leverage
    only lowers the margin; it never raises the risk.
    """

    def __init__(self, broker: PaperBroker, leverage: Decimal = Decimal(1)) -> None:
        self.broker = broker
        self.leverage = leverage

    def submit(self, decision: Decision, verdict: Verdict, regime: RegimeMap) -> ExecutionReport:
        if not verdict.approved or decision.action == "HOLD":
            return self._rejected("Not approved by RiskGate; nothing opened.")
        if any(p.symbol == decision.symbol for p in self.broker.open_positions):
            return self._rejected(f"A {decision.symbol} position is already open.")

        side = Side.BUY if decision.action == "ENTER_LONG" else Side.SELL
        try:
            quote = self.broker.fresh_quote(decision.symbol)
            entry = self.broker.entry_price(side, quote)
            distance = entry * Decimal(str(regime.atrPct)) / 100 * Decimal(str(STOP_ATR))
            stop = entry - side.sign * distance
            target = entry + side.sign * distance * Decimal(str(TARGET_R))
            if distance <= 0 or stop <= 0 or target <= 0:
                return self._rejected("ATR gives no usable stop distance.")
            quantity = (
                Decimal(str(verdict.finalRiskAmount)) / self.broker.loss_per_unit(side, entry, stop)
            ).quantize(self.broker.config.min_quantity, rounding=ROUND_DOWN)
            order = self.broker.submit_order(
                decision.symbol,
                side,
                quantity,
                stop,
                take_profit=target,
                leverage=self.leverage,
                quote=quote,
            )
        except OrderRejected as error:
            return self._rejected(str(error))
        return ExecutionReport(
            sink="paper",
            accepted=True,
            orderId=f"paper-{order.id}",
            note=(
                f"Simulated {side} of {quantity} {decision.symbol}, stop {stop:.5f}, "
                f"target {target:.5f}. No order was sent anywhere."
            ),
        )

    @staticmethod
    def _rejected(note: str) -> ExecutionReport:
        return ExecutionReport(sink="paper", accepted=False, note=note)


def close_expired(broker: PaperBroker, now: datetime) -> None:
    """The backtest's time exit. If the price is stale, the next call tries again."""
    for position in broker.open_positions:
        if now - position.opened_at >= MAX_HOLD:
            try:
                broker.close_position(position.id, ExitReason.TIME)
            except OrderRejected as error:
                logger.warning("time exit of position %s postponed: %s", position.id, error)


def build_paper_pipeline(
    candles: CandleSource,
    broker: PaperBroker,
    risk_settings: Callable[[], RiskSettings],
    *,
    leverage: Decimal = Decimal(1),
    calendar: MarketCalendar = "24x7",
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    data_label: PriceDataLabel = "LIVE_PRICES",
) -> TradingPipeline:
    """The same analytics, engine and risk gate as the API, on the paper account."""
    return TradingPipeline(
        candles=candles,
        account=broker,
        signal_source=AnalyticsSignalSource(calendar=calendar, clock=clock),
        engine=RuleDecisionEngine(),
        risk_gate=HardRiskGate(),
        sink=PaperSink(broker, leverage),
        risk_settings=risk_settings,
        data_label=data_label,
    )
