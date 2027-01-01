from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.domain.quotes import Quote


class Side(StrEnum):
    BUY = "buy"  # opens a long position
    SELL = "sell"  # opens a short position

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(StrEnum):
    OPEN = "open"
    FILLED = "filled"
    CANCELLED = "cancelled"


class ExitReason(StrEnum):
    MANUAL = "manual"
    TIME = "time"
    SIGNAL = "signal"  # the strategy no longer wants the position
    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    LIQUIDATION = "liquidation"


@dataclass(frozen=True)
class BrokerConfig:
    initial_balance: Decimal = Decimal("10000")
    fee_rate: Decimal = Decimal("0.004")  # 0.40% of notional, charged on entry and on exit
    slippage_rate: Decimal = Decimal("0.0005")  # 0.05%, always against the trade
    max_quote_age: timedelta = timedelta(seconds=10)
    max_leverage: Decimal = Decimal("5")
    maintenance_margin_rate: Decimal = Decimal("0.005")  # of entry notional
    min_quantity: Decimal = Decimal("0.00001")

    def __post_init__(self) -> None:
        if self.initial_balance <= 0:
            raise ValueError("initial_balance must be positive")
        if not 0 <= self.fee_rate < 1 or not 0 <= self.slippage_rate < 1:
            raise ValueError("fee_rate and slippage_rate must be in [0, 1)")
        if self.max_leverage < 1:
            raise ValueError("max_leverage must be at least 1")
        if not 0 <= self.maintenance_margin_rate < 1 / self.max_leverage:
            raise ValueError("maintenance_margin_rate must be below 1 / max_leverage")
        if self.max_quote_age <= timedelta(0) or self.min_quantity <= 0:
            raise ValueError("max_quote_age and min_quantity must be positive")


@dataclass(frozen=True)
class Bar:
    """A candle expressed as bid/ask quotes."""

    open: Quote
    high: Quote
    low: Quote
    close: Quote

    @classmethod
    def from_quote(cls, quote: Quote) -> "Bar":
        return cls(quote, quote, quote, quote)


@dataclass
class Order:
    id: int
    symbol: str
    side: Side
    order_type: OrderType
    quantity: Decimal
    stop_loss: Decimal
    take_profit: Decimal | None
    limit_price: Decimal | None
    leverage: Decimal
    created_at: datetime
    status: OrderStatus = OrderStatus.OPEN
    position_id: int | None = None
    cancel_reason: str | None = None


@dataclass
class Position:
    id: int
    symbol: str
    side: Side
    quantity: Decimal
    entry_price: Decimal
    leverage: Decimal
    margin: Decimal
    liquidation_price: Decimal
    stop_loss: Decimal
    take_profit: Decimal | None
    opened_at: datetime
    entry_fee: Decimal
    exit_price: Decimal | None = None
    exit_fee: Decimal | None = None
    exit_reason: ExitReason | None = None
    closed_at: datetime | None = None
    net_pnl: Decimal | None = None  # after both fees

    @property
    def is_open(self) -> bool:
        return self.closed_at is None

    def gross_pnl(self, exit_price: Decimal) -> Decimal:
        return (exit_price - self.entry_price) * self.quantity * self.side.sign


@dataclass(frozen=True)
class DrawdownReset:
    """A person allowed trading again after the drawdown limit stopped it."""

    time: datetime
    old_peak: Decimal
    equity: Decimal
