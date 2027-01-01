"""Mid-term strategy for the paper account: hold BTC while it is above its 100-day average.

Once a week the Sunday close (UTC) is compared with the average of the last 100 daily closes.
Above it the account holds a long position until a later Sunday closes below; otherwise it
holds cash. It never goes short. This is the "above 100-day average" rule of
app/research/slow_trend.py plus a stop.

With the risk agent on, RiskGate sizes the position (0.5% at risk, about 2.5% of the account)
and can refuse it. With the agent paused, a position uses the whole account and no risk limit
applies. That is only for this simulated account; RiskGate itself is unchanged.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

from app.decision.risk_gate import HardRiskGate
from app.domain.ports import MarketDataUnavailable
from app.domain.schemas import Decision, MarketCandle, RiskSettings, VolatilityState
from app.paper.broker import OrderRejected, PaperBroker
from app.paper.models import ExitReason, Side

logger = logging.getLogger(__name__)

AVERAGE_DAYS = 100
# Wide on purpose: the weekly decision is the normal exit, the stop is for a crash in between.
STOP_DISTANCE = Decimal("0.20")
DAY = timedelta(days=1)
# The gate only scales down for intraday volatility, which this strategy does not measure.
NORMAL_VOLATILITY = VolatilityState(
    regime="normal", expansion=False, bandWidthPct=0, sizeMultiplier=1
)


def week_start(now: datetime) -> datetime:
    """Monday 00:00 UTC, when the Sunday candle has closed."""
    midnight = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - DAY * midnight.weekday()


def sunday_trend(candles: Sequence[MarketCandle], monday: datetime) -> tuple[float, float]:
    """(Sunday close, 100-day average). A missing day is an error, never a shorter average."""
    history = [c for c in candles if c.timestamp < monday][-AVERAGE_DAYS:]
    expected = [monday - DAY * i for i in range(AVERAGE_DAYS, 0, -1)]
    if [c.timestamp for c in history] != expected:
        raise MarketDataUnavailable(
            f"The {AVERAGE_DAYS} daily candles up to Sunday are not complete yet."
        )
    return history[-1].close, sum(c.close for c in history) / AVERAGE_DAYS


class TrendSession:
    """Brings the account in line with this week's trend. Every step can safely be repeated."""

    def __init__(
        self,
        symbol: str,
        daily_candles: Callable[[int], list[MarketCandle]],
        broker: PaperBroker,
        risk_settings: Callable[[], RiskSettings] | None,  # None: the risk agent is paused
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.symbol = symbol
        self._daily_candles = daily_candles
        self._broker = broker
        self._risk_settings = risk_settings
        self._clock = clock
        self._gate = HardRiskGate()
        self._week: datetime | None = None
        self._up = False
        self._last_note = ""

    def step(self) -> None:
        """One pass. Anything that fails is tried again on the next pass."""
        try:
            if not self._broker.poll(self.symbol):
                self._note("stale price; no fills")
                return
            self.decide()
        except (MarketDataUnavailable, OrderRejected) as error:
            self._note(str(error))

    def decide(self) -> None:
        monday = week_start(self._clock())
        if monday != self._week:
            # Enough candles for the whole week, in case the program starts on a Sunday.
            close, average = sunday_trend(self._daily_candles(AVERAGE_DAYS + 8), monday)
            self._up, self._week = close > average, monday
            self._note(
                f"week of {monday:%Y-%m-%d}: Sunday close {close:.2f}, {AVERAGE_DAYS}-day average "
                f"{average:.2f}: {'hold BTC' if self._up else 'hold cash'}"
            )
        mine = [p for p in self._broker.open_positions if p.symbol == self.symbol]
        if mine and not self._up:
            for position in mine:
                self._broker.close_position(position.id, ExitReason.SIGNAL)
                self._note(f"closed at {position.exit_price:.2f}, net {position.net_pnl:.2f}")
        elif self._up and not mine and not self._stopped_since(monday):
            self._enter(monday)

    def _stopped_since(self, monday: datetime) -> bool:
        """After a stop, wait for the next Sunday instead of buying straight back."""
        return any(
            p.symbol == self.symbol
            and p.exit_reason in (ExitReason.STOP_LOSS, ExitReason.LIQUIDATION)
            and p.closed_at is not None
            and p.closed_at > monday
            for p in self._broker.positions
        )

    def _enter(self, monday: datetime) -> None:
        risk_amount = None
        if self._risk_settings is not None:
            risk_amount = self._approved_risk(monday, self._risk_settings())
            if risk_amount is None:
                return
        quote = self._broker.fresh_quote(self.symbol)
        entry = self._broker.entry_price(Side.BUY, quote)
        stop = entry * (1 - STOP_DISTANCE)
        if risk_amount is None:
            quantity = self._broker.available_balance / (entry * (1 + self._broker.config.fee_rate))
        else:
            quantity = risk_amount / self._broker.loss_per_unit(Side.BUY, entry, stop)
        quantity = quantity.quantize(self._broker.config.min_quantity, rounding=ROUND_DOWN)
        self._broker.submit_order(self.symbol, Side.BUY, quantity, stop, quote=quote)
        self._note(f"simulated buy of {quantity} at {entry:.2f}, stop {stop:.2f}")

    def _approved_risk(self, monday: datetime, settings: RiskSettings) -> Decimal | None:
        """The amount RiskGate lets this trade lose, or None if it refuses the trade."""
        decision = Decision(
            cycleId=f"trend-{monday:%Y-%m-%d}",
            symbol=self.symbol,
            action="ENTER_LONG",
            confidence=1,
            citedSignals=[],
            rationale=f"Sunday close above the {AVERAGE_DAYS}-day average.",
            requiresCritic=False,
        )
        verdict = self._gate.check(
            decision, NORMAL_VOLATILITY, self._broker.get_account_state(), settings
        )
        if not verdict.approved:
            self._note(f"not opened: {verdict.vetoReason}")
            return None
        return Decimal(str(verdict.finalRiskAmount))

    def _note(self, text: str) -> None:
        """Log a message once, not on every pass."""
        if text != self._last_note:
            logger.info("%s", text)
            self._last_note = text
