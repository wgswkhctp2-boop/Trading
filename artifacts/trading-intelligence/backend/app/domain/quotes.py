"""A bid/ask quote. Decimal, because the paper broker settles cash with it."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: Decimal
    ask: Decimal
    last: Decimal
    time: datetime

    def __post_init__(self) -> None:
        if not all(p.is_finite() for p in (self.bid, self.ask, self.last)):
            raise ValueError("price is not a finite number")
        if self.bid <= 0 or self.last <= 0 or self.ask < self.bid:
            raise ValueError(f"invalid prices: bid={self.bid} ask={self.ask} last={self.last}")
        if self.time.tzinfo is None:
            raise ValueError("quote time must be timezone-aware")
