"""Keeps the live paper account in one JSON file, so it survives a restart."""

import fcntl
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from app.domain.ports import QuoteProvider
from app.domain.quotes import Quote
from app.paper.broker import PaperBroker
from app.paper.models import BrokerConfig, DrawdownReset, Order, Position

logger = logging.getLogger(__name__)

SAVE_EVERY_SECONDS = 60


class StateError(Exception):
    """The account file cannot be used. It is never replaced by a new account."""


class SavedAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    symbol: str
    strategy: str
    saved_at: AwareDatetime
    initial_balance: Decimal
    fee_rate: Decimal
    slippage_rate: Decimal
    balance: Decimal
    peak_equity: Decimal
    orders: list[Order]
    positions: list[Position]
    last_quotes: dict[str, Quote]
    drawdown_resets: list[DrawdownReset]


class AccountFile:
    """One account file, locked while open so that two programs cannot trade on it."""

    def __init__(
        self,
        path: Path,
        symbol: str,
        strategy: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.path = path
        self._symbol = symbol
        self._strategy = strategy
        self._clock = clock
        self._saved_trades: list[tuple] | None = None
        self._saved_at = 0.0

    def __enter__(self) -> "AccountFile":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A separate file, because saving replaces the account file itself.
        self._lock = open(f"{self.path}.lock", "w")  # noqa: SIM115
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock.close()
            raise StateError(f"another program is using {self.path}") from None
        return self

    def __exit__(self, *_: object) -> None:
        self._lock.close()

    def open(self, provider: QuoteProvider, config: BrokerConfig) -> PaperBroker:
        """The saved account, or a new one if there is no file yet."""
        broker = PaperBroker(provider, config, self._clock)
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self.save(broker)
            logger.info("new account with %s USD", broker.balance)
            return broker
        try:
            saved = SavedAccount.model_validate_json(text)
        except ValidationError as error:
            raise StateError(f"{self.path} is damaged or from another version: {error}") from error
        self._check(saved, config)

        broker.balance = saved.balance
        broker.peak_equity = saved.peak_equity
        broker.orders = saved.orders
        broker.positions = saved.positions
        broker.last_quotes = saved.last_quotes
        broker.drawdown_resets = saved.drawdown_resets
        away = self._clock() - saved.saved_at
        logger.info(
            "account continues: equity %.2f, %d trades, last saved %s",
            broker.equity,
            len(broker.positions),
            saved.saved_at.isoformat(timespec="seconds"),
        )
        if broker.open_positions or broker.open_orders:
            logger.warning(
                "the program was off for %d min with something open; stops and targets touched "
                "in that time were not seen and are checked from the current price on",
                away.total_seconds() // 60,
            )
        return broker

    def save(self, broker: PaperBroker) -> None:
        saved = SavedAccount(
            symbol=self._symbol,
            strategy=self._strategy,
            saved_at=self._clock(),
            initial_balance=broker.config.initial_balance,
            fee_rate=broker.config.fee_rate,
            slippage_rate=broker.config.slippage_rate,
            balance=broker.balance,
            peak_equity=broker.peak_equity,
            orders=broker.orders,
            positions=broker.positions,
            last_quotes=broker.last_quotes,
            drawdown_resets=broker.drawdown_resets,
        )
        # Write a full copy first: a crash leaves either the old file or the new one.
        temporary = Path(f"{self.path}.tmp")
        with open(temporary, "w", encoding="utf-8") as file:
            file.write(saved.model_dump_json(indent=1))
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, self.path)
        self._saved_trades = _trades(broker)
        self._saved_at = time.monotonic()

    def save_if_needed(self, broker: PaperBroker) -> None:
        """Save at once after a trade or an order change, otherwise once a minute."""
        due = time.monotonic() - self._saved_at >= SAVE_EVERY_SECONDS
        if due or _trades(broker) != self._saved_trades:
            self.save(broker)

    def _check(self, saved: SavedAccount, config: BrokerConfig) -> None:
        if saved.symbol != self._symbol:
            raise StateError(f"{self.path} is a {saved.symbol} account, not {self._symbol}")
        if saved.strategy != self._strategy:
            raise StateError(
                f"{self.path} belongs to the {saved.strategy} strategy, not {self._strategy}"
            )
        for name in ("initial_balance", "fee_rate", "slippage_rate"):
            old, new = getattr(saved, name), getattr(config, name)
            if old != new:
                raise StateError(
                    f"{self.path} was started with {name} {old}, not {new}; "
                    "use the same value or another --state file"
                )
        booked = sum(
            (p.net_pnl if p.net_pnl is not None else -p.entry_fee) for p in saved.positions
        )
        if abs(saved.initial_balance + booked - saved.balance) > Decimal("0.01"):
            raise StateError(f"{self.path} is damaged: the balance does not match the trades")
        if saved.peak_equity <= 0 or any(
            p.symbol not in saved.last_quotes for p in saved.positions if p.is_open
        ):
            raise StateError(f"{self.path} is damaged: the peak or the last price is missing")


def _trades(broker: PaperBroker) -> list[tuple]:
    return [(o.id, o.status) for o in broker.orders] + [
        (p.id, p.closed_at) for p in broker.positions
    ]
