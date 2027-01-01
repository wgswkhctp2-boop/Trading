"""Simulated broker. It has no connection to any trading API.

Buys fill at the ask and sells at the bid, plus slippage and a fee. Each filled order becomes
its own position with isolated margin.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from app.domain.ports import MarketDataUnavailable, QuoteProvider
from app.domain.quotes import Quote
from app.domain.schemas import AccountState
from app.paper.models import (
    Bar,
    BrokerConfig,
    DrawdownReset,
    ExitReason,
    Order,
    OrderStatus,
    OrderType,
    Position,
    Side,
)


class OrderRejected(Exception):
    """The order breaks a rule of the simulator; nothing was opened."""


class PaperBroker:
    def __init__(
        self,
        provider: QuoteProvider,
        config: BrokerConfig | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.config = config or BrokerConfig()
        self.balance = self.config.initial_balance  # cash after realised P&L and fees
        self.orders: list[Order] = []
        self.positions: list[Position] = []
        self._provider = provider
        self._clock = clock
        self.last_quotes: dict[str, Quote] = {}
        self.peak_equity = self.balance  # drawdown is measured from here
        self.drawdown_resets: list[DrawdownReset] = []

    # --- account ---

    @property
    def open_positions(self) -> list[Position]:
        return [p for p in self.positions if p.is_open]

    @property
    def open_orders(self) -> list[Order]:
        return [o for o in self.orders if o.status is OrderStatus.OPEN]

    @property
    def unrealized_pnl(self) -> Decimal:
        """Open P&L at the last known prices, before exit costs."""
        return sum(
            (
                p.gross_pnl(_exit_side(p.side, self.last_quotes[p.symbol]))
                for p in self.open_positions
            ),
            Decimal(0),
        )

    @property
    def equity(self) -> Decimal:
        return self.balance + self.unrealized_pnl

    @property
    def available_balance(self) -> Decimal:
        """Funds for new positions. Open losses reduce it; open profits do not add to it."""
        used = sum((p.margin for p in self.open_positions), Decimal(0))
        reserved = sum((self._reservation(o) for o in self.open_orders), Decimal(0))
        return self.balance - used - reserved + min(Decimal(0), self.unrealized_pnl)

    @property
    def drawdown_percent(self) -> Decimal:
        equity = max(self.equity, Decimal("0.01"))
        return max(Decimal(0), (self.peak_equity - equity) / self.peak_equity * 100)

    def reset_drawdown(self) -> DrawdownReset:
        """Measure drawdown from today's equity again, and keep a record of it.

        RiskGate stops new trades at the drawdown limit. An account without positions cannot
        earn its way back, so a person has to decide to go on. Nothing calls this on its own.
        """
        if self.open_positions or self.open_orders:
            raise ValueError("close every position and order first")
        if self.equity <= 0:
            raise ValueError("the account is empty")
        reset = DrawdownReset(self._clock(), self.peak_equity, self.equity)
        self.drawdown_resets.append(reset)
        self.peak_equity = self.equity
        return reset

    def get_account_state(self) -> AccountState:
        """AccountSource port: what RiskGate sees. Pending orders count as open positions."""
        # AccountState needs positive equity; a wiped-out account still shows a 100% drawdown.
        equity = max(self.equity, Decimal("0.01"))
        today = self._clock().astimezone(UTC).date()
        realised = sum(
            (p.net_pnl for p in self.positions if p.net_pnl is not None and _day(p) == today),
            Decimal(0),
        ) - sum((p.entry_fee for p in self.open_positions), Decimal(0))
        at_risk = sum((self.risk_to_stop(p) for p in self.open_positions), Decimal(0)) + sum(
            (self._order_risk(o) for o in self.open_orders), Decimal(0)
        )
        return AccountState(
            currency="USD",
            equity=float(equity),
            dayPnlPercent=float(realised / equity * 100),
            openRiskPercent=float(at_risk / equity * 100),
            openPositions=len(self.open_positions) + len(self.open_orders),
            drawdownPercent=float(self.drawdown_percent),
        )

    def loss_per_unit(self, side: Side, entry: Decimal, stop_loss: Decimal) -> Decimal:
        """Loss per unit if the stop fills: price move, slippage and both fees."""
        stop_fill = self._slip(stop_loss, side.opposite)
        return (entry - stop_fill) * side.sign + (entry + stop_fill) * self.config.fee_rate

    def risk_to_stop(self, position: Position) -> Decimal:
        """Further loss if the stop fills now. The entry fee is already paid."""
        per_unit = self.loss_per_unit(position.side, position.entry_price, position.stop_loss)
        return max(Decimal(0), per_unit * position.quantity - position.entry_fee)

    def entry_price(self, side: Side, quote: Quote) -> Decimal:
        """Expected fill of a market order."""
        return self._slip(_entry_side(side, quote), side)

    def fresh_quote(self, symbol: str) -> Quote:
        try:
            quote = self._provider.get_quote(symbol)
        except MarketDataUnavailable as error:
            raise OrderRejected(f"No price: {error}") from error
        if not self._is_fresh(quote):
            raise OrderRejected(f"The {symbol} price is stale (quote time {quote.time}).")
        self.last_quotes[symbol] = quote
        return quote

    # --- orders ---

    def submit_order(
        self,
        symbol: str,
        side: Side,
        quantity: Decimal,
        stop_loss: Decimal,
        *,
        order_type: OrderType = OrderType.MARKET,
        limit_price: Decimal | None = None,
        take_profit: Decimal | None = None,
        leverage: Decimal = Decimal(1),
        quote: Quote | None = None,
    ) -> Order:
        """Open at the market or leave a limit order. ``quote`` reuses a price already sized on."""
        side, order_type = Side(side), OrderType(order_type)
        self._validate_numbers(quantity, stop_loss, limit_price, take_profit, leverage)
        if (order_type is OrderType.LIMIT) != (limit_price is not None):
            raise OrderRejected("limit_price is required for limit orders and only for them")

        if quote is None:
            quote = self.fresh_quote(symbol)
        elif quote.symbol != symbol or not self._is_fresh(quote):
            raise OrderRejected(f"The supplied quote is stale or not for {symbol}.")
        market_price = self.entry_price(side, quote)
        entry = market_price if limit_price is None else limit_price
        # A market position is valued at the exit side at once, so that side bounds the stop.
        stop_reference = _exit_side(side, quote) if limit_price is None else limit_price
        if (stop_reference - stop_loss) * side.sign <= 0:
            raise OrderRejected("stop_loss must be on the losing side of the price")
        if take_profit is not None and (take_profit - entry) * side.sign <= 0:
            raise OrderRejected("take_profit must be on the winning side of the entry")
        if (stop_loss - self._liquidation_price(side, entry, leverage)) * side.sign <= 0:
            raise OrderRejected("liquidation would come before the stop; lower the leverage")

        order = Order(
            len(self.orders) + 1,
            symbol,
            side,
            order_type,
            quantity,
            stop_loss,
            take_profit,
            limit_price,
            leverage,
            self._clock(),
        )
        required = self._required_funds(quantity, entry, leverage)
        if required > self.available_balance:
            raise OrderRejected(
                f"not enough funds: need {required:.2f}, have {self.available_balance:.2f}"
            )
        self.orders.append(order)
        if limit_price is None:
            self._open_position(order, market_price, quote.time)
        elif (limit_price - _entry_side(side, quote)) * side.sign >= 0:
            self._open_position(order, _at_least(market_price, limit_price, side), quote.time)
        return order

    def cancel_order(self, order_id: int) -> None:
        for order in self.open_orders:
            if order.id == order_id:
                self._cancel(order, "cancelled by the user")
                return
        raise ValueError(f"no open order {order_id}")

    def close_position(self, position_id: int, reason: ExitReason = ExitReason.MANUAL) -> Position:
        """Close at the market. This also needs a fresh price."""
        for position in self.open_positions:
            if position.id == position_id:
                quote = self.fresh_quote(position.symbol)
                self._close(position, _exit_side(position.side, quote), reason, quote.time)
                return position
        raise ValueError(f"no open position {position_id}")

    # --- incoming prices ---

    def poll(self, symbol: str) -> bool:
        """Fetch a price and act on it. False: the price was stale and nothing was done."""
        return self.process_bar(symbol, Bar.from_quote(self._provider.get_quote(symbol)))

    def process_bar(self, symbol: str, bar: Bar) -> bool:
        """Act on limits, stops, targets and liquidations.

        The order of prices inside a bar is unknown, so the worse outcome is assumed.
        """
        if any(q.symbol != symbol for q in (bar.open, bar.high, bar.low, bar.close)):
            raise ValueError(f"the bar is not for {symbol}")
        if not self._is_fresh(bar.close):
            return False
        for position in self.open_positions:
            if position.symbol == symbol:
                self._check_exit(position, bar)
        self.last_quotes[symbol] = bar.close
        for order in self.open_orders:
            if order.symbol == symbol:
                self._check_limit(order, bar)
        self.peak_equity = max(self.peak_equity, self.equity)
        return True

    def _check_limit(self, order: Order, bar: Bar) -> None:
        side, limit = order.side, order.limit_price
        assert limit is not None
        open_price = _entry_side(side, bar.open)
        best_price = _entry_side(side, bar.low if side is Side.BUY else bar.high)
        at_open = (limit - open_price) * side.sign >= 0
        if not at_open and (limit - best_price) * side.sign < 0:
            return
        price = _at_least(self._slip(open_price, side), limit, side) if at_open else limit
        required = self._required_funds(order.quantity, price, order.leverage)
        # The order's own reservation is already taken out of the available balance.
        if required > self.available_balance + self._reservation(order):
            self._cancel(order, "not enough funds at the time of the fill")
            return
        position = self._open_position(order, price, bar.close.time)
        # After an intrabar entry, the target may have traded before the fill.
        self._check_exit(position, bar, allow_take_profit=at_open)

    def _check_exit(self, position: Position, bar: Bar, allow_take_profit: bool = True) -> None:
        side, sign = position.side, position.side.sign
        long = side is Side.BUY
        open_price = _exit_side(side, bar.open)
        worst = _exit_side(side, bar.low if long else bar.high)
        best = _exit_side(side, bar.high if long else bar.low)
        target = position.take_profit if allow_take_profit else None

        if (open_price - position.liquidation_price) * sign <= 0:
            self._close(position, open_price, ExitReason.LIQUIDATION, bar.close.time)
        elif (open_price - position.stop_loss) * sign <= 0:  # gap: worse than the stop
            self._close(position, open_price, ExitReason.STOP_LOSS, bar.close.time)
        elif target is not None and (open_price - target) * sign >= 0:
            self._close(position, open_price, ExitReason.TAKE_PROFIT, bar.close.time)
        elif (worst - position.stop_loss) * sign <= 0:
            self._close(position, position.stop_loss, ExitReason.STOP_LOSS, bar.close.time)
        elif target is not None and (best - target) * sign >= 0:
            self._close(position, target, ExitReason.TAKE_PROFIT, bar.close.time)

    # --- settlement ---

    def _open_position(self, order: Order, price: Decimal, time: datetime) -> Position:
        notional = price * order.quantity
        fee = notional * self.config.fee_rate
        position = Position(
            id=len(self.positions) + 1,
            symbol=order.symbol,
            side=order.side,
            quantity=order.quantity,
            entry_price=price,
            leverage=order.leverage,
            margin=notional / order.leverage,
            liquidation_price=self._liquidation_price(order.side, price, order.leverage),
            stop_loss=order.stop_loss,
            take_profit=order.take_profit,
            opened_at=time,
            entry_fee=fee,
        )
        self.balance -= fee
        order.status = OrderStatus.FILLED
        order.position_id = position.id
        self.positions.append(position)
        return position

    def _close(
        self, position: Position, price: Decimal, reason: ExitReason, time: datetime
    ) -> None:
        exit_side = position.side.opposite
        price = self._slip(price, exit_side)
        if reason is ExitReason.TAKE_PROFIT:  # a limit order: never worse
            assert position.take_profit is not None
            price = _at_least(price, position.take_profit, exit_side)
        fee = price * position.quantity * self.config.fee_rate
        gross = position.gross_pnl(price)
        self.balance += gross - fee
        position.exit_price = price
        position.exit_fee = fee
        position.exit_reason = reason
        position.closed_at = time
        position.net_pnl = gross - fee - position.entry_fee

    def _liquidation_price(self, side: Side, entry: Decimal, leverage: Decimal) -> Decimal:
        return entry * (1 - side.sign * (1 / leverage - self.config.maintenance_margin_rate))

    def _required_funds(self, quantity: Decimal, price: Decimal, leverage: Decimal) -> Decimal:
        return quantity * price * (1 / leverage + self.config.fee_rate)

    def _reservation(self, order: Order) -> Decimal:
        assert order.limit_price is not None
        return self._required_funds(order.quantity, order.limit_price, order.leverage)

    def _order_risk(self, order: Order) -> Decimal:
        assert order.limit_price is not None
        per_unit = self.loss_per_unit(order.side, order.limit_price, order.stop_loss)
        return per_unit * order.quantity

    def _slip(self, price: Decimal, side: Side) -> Decimal:
        return price * (1 + side.sign * self.config.slippage_rate)

    @staticmethod
    def _cancel(order: Order, reason: str) -> None:
        order.status = OrderStatus.CANCELLED
        order.cancel_reason = reason

    # --- validation ---

    def _is_fresh(self, quote: Quote) -> bool:
        # A time well in the future means the clocks disagree, so the age is unknown.
        return abs(self._clock() - quote.time) <= self.config.max_quote_age

    def _validate_numbers(
        self,
        quantity: Decimal,
        stop_loss: Decimal,
        limit_price: Decimal | None,
        take_profit: Decimal | None,
        leverage: Decimal,
    ) -> None:
        if stop_loss is None:
            raise OrderRejected("stop_loss is required")
        for name, value in (
            ("quantity", quantity),
            ("stop_loss", stop_loss),
            ("limit_price", limit_price),
            ("take_profit", take_profit),
            ("leverage", leverage),
        ):
            if value is None and name in ("limit_price", "take_profit"):
                continue
            if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
                raise OrderRejected(f"{name} must be a positive Decimal")
        if quantity < self.config.min_quantity:
            raise OrderRejected(f"the minimum quantity is {self.config.min_quantity}")
        if not 1 <= leverage <= self.config.max_leverage:
            raise OrderRejected(f"leverage must be between 1 and {self.config.max_leverage}")


def _entry_side(side: Side, quote: Quote) -> Decimal:
    return quote.ask if side is Side.BUY else quote.bid


def _exit_side(side: Side, quote: Quote) -> Decimal:
    return quote.bid if side is Side.BUY else quote.ask


def _at_least(price: Decimal, limit: Decimal, side: Side) -> Decimal:
    """The price, or the limit if the price is worse than it."""
    return min(price, limit) if side is Side.BUY else max(price, limit)


def _day(position: Position):
    return position.closed_at.astimezone(UTC).date() if position.closed_at else None
