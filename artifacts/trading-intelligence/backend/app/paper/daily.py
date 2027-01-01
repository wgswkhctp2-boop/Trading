"""Mid-term strategy for the paper account: hold BTC while several daily signals agree.

After every daily candle (00:00 UTC) the four signals in app/analytics/daily.py vote. The account
buys on any day when at least 3 of them say "up" and sells when at most 1 still does; otherwise
it keeps what it has. It never goes short. Tested in docs/research/2027-01-consensus.md.

RiskGate decides on every entry with the limits in LIMITS. They are higher than the 0.5%, 2%
and 8% used elsewhere, because this account is simulated and trades only a few times a year.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal

from app.analytics.daily import HISTORY_DAYS, position, votes
from app.decision.risk_gate import HardRiskGate
from app.domain.ports import MarketDataUnavailable
from app.domain.schemas import Decision, MarketCandle, RiskSettings, VolatilityState
from app.paper.broker import OrderRejected, PaperBroker
from app.paper.models import ExitReason, Side

logger = logging.getLogger(__name__)

# Wide on purpose: the signals are the normal exit, the stop is for a sudden crash.
STOP_DISTANCE = Decimal("0.20")
DAY = timedelta(days=1)
LIMITS = RiskSettings(
    riskPerTradePercent=2, dailyLossLimitPercent=4, maxDrawdownPercent=15, maxOpenPositions=1
)
# The gate only scales down for intraday volatility, which this strategy does not measure.
NORMAL_VOLATILITY = VolatilityState(
    regime="normal", expansion=False, bandWidthPct=0, sizeMultiplier=1
)


def closed_history(candles: Sequence[MarketCandle], today: datetime) -> list[MarketCandle]:
    """The last HISTORY_DAYS closed days. A missing day is an error, never a shorter history."""
    history = [c for c in candles if c.timestamp < today][-HISTORY_DAYS:]
    if [c.timestamp for c in history] != [today - DAY * i for i in range(HISTORY_DAYS, 0, -1)]:
        raise MarketDataUnavailable(f"The last {HISTORY_DAYS} daily candles are not complete yet.")
    return history


class DailySession:
    """Brings the account in line with today's votes. Every step can safely be repeated."""

    def __init__(
        self,
        symbol: str,
        daily_candles: Callable[[int], list[MarketCandle]],
        broker: PaperBroker,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.symbol = symbol
        self._daily_candles = daily_candles
        self._broker = broker
        self._clock = clock
        self._gate = HardRiskGate(
            risk_cap=LIMITS.riskPerTradePercent, daily_cap=LIMITS.dailyLossLimitPercent
        )
        self._day: datetime | None = None
        self._votes = 0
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
        today = self._clock().astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        if today != self._day:
            result = votes(closed_history(self._daily_candles(HISTORY_DAYS + 1), today))
            self._votes, self._day = sum(result.values()), today
            listed = ", ".join(f"{name}: {'up' if up else 'down'}" for name, up in result.items())
            self._note(f"{today:%Y-%m-%d}: {self._votes} of {len(result)} signals agree ({listed})")
        mine = [p for p in self._broker.open_positions if p.symbol == self.symbol]
        hold = position(self._votes, held=bool(mine))
        if mine and not hold:
            for open_position in mine:
                closed = self._broker.close_position(open_position.id, ExitReason.SIGNAL)
                self._note(f"closed at {closed.exit_price:.2f}, net {closed.net_pnl:.2f}")
        elif hold and not mine and not self._stopped_since(today):
            self._enter(today)

    def _stopped_since(self, today: datetime) -> bool:
        """After a stop, wait for the next daily vote instead of buying straight back."""
        return any(
            p.symbol == self.symbol
            and p.exit_reason in (ExitReason.STOP_LOSS, ExitReason.LIQUIDATION)
            and p.closed_at is not None
            and p.closed_at > today
            for p in self._broker.positions
        )

    def _enter(self, today: datetime) -> None:
        decision = Decision(
            cycleId=f"daily-{today:%Y-%m-%d}",
            symbol=self.symbol,
            action="ENTER_LONG",
            confidence=1,
            citedSignals=[],
            rationale=f"{self._votes} daily signals agree.",
            requiresCritic=False,
        )
        verdict = self._gate.check(
            decision, NORMAL_VOLATILITY, self._broker.get_account_state(), LIMITS
        )
        if not verdict.approved:
            self._note(f"not opened: {verdict.vetoReason}")
            return
        quote = self._broker.fresh_quote(self.symbol)
        entry = self._broker.entry_price(Side.BUY, quote)
        stop = entry * (1 - STOP_DISTANCE)
        per_unit = self._broker.loss_per_unit(Side.BUY, entry, stop)
        quantity = (Decimal(str(verdict.finalRiskAmount)) / per_unit).quantize(
            self._broker.config.min_quantity, rounding=ROUND_DOWN
        )
        self._broker.submit_order(self.symbol, Side.BUY, quantity, stop, quote=quote)
        self._note(f"simulated buy of {quantity} at {entry:.2f}, stop {stop:.2f}")

    def _note(self, text: str) -> None:
        """Log a message once, not on every pass."""
        if text != self._last_note:
            logger.info("%s", text)
            self._last_note = text
