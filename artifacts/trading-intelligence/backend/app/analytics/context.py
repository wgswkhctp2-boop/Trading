"""Market context: trading session, liquidity, estimated spread and data quality."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from app.analytics.features import MIN_BARS
from app.domain.schemas import DataQuality, MarketCandle, Session

BAR_INTERVAL = timedelta(minutes=15)
# A series whose newest bar is older than this, relative to "now", is stale.
STALE_AFTER = BAR_INTERVAL * 2

Liquidity = Literal["LOW", "NORMAL", "HIGH"]
# Which gaps between bars are normal market closures rather than missing data.
#   "24x7": none (crypto, and the simulated demo series).
#   "fx":   the weekend close and the Christmas / New Year holidays.
MarketCalendar = Literal["24x7", "fx"]
MAX_WEEKEND_GAP = timedelta(hours=72)
MAX_HOLIDAY_GAP = timedelta(hours=48)
_HOLIDAYS = {(12, 24), (12, 25), (12, 26), (12, 31), (1, 1), (1, 2)}

_SESSION_LIQUIDITY: dict[Session, Liquidity] = {
    "asia": "NORMAL",
    "london": "HIGH",
    "new_york": "HIGH",
    "off_hours": "LOW",
}
# Simulated spread in percent of price, by liquidity bucket. Demo values only.
_SPREAD_PCT: dict[Liquidity, float] = {"LOW": 0.04, "NORMAL": 0.02, "HIGH": 0.01}


@dataclass(frozen=True)
class MarketContext:
    session: Session
    liquidity: Liquidity
    spread_pct: float
    data_quality: DataQuality
    quality_note: str


def session_for(ts: datetime) -> Session:
    hour = ts.hour
    if 0 <= hour < 7:
        return "asia"
    if 7 <= hour < 13:
        return "london"
    if 13 <= hour < 21:
        return "new_york"
    return "off_hours"


def assess(
    candles: Sequence[MarketCandle],
    now: datetime | None = None,
    calendar: MarketCalendar = "24x7",
) -> MarketContext:
    """Build the context for the newest candle.

    ``now`` defaults to the newest candle's timestamp, which is what a cycle running on
    freshly closed bars sees. Pass an explicit ``now`` to detect stale inputs.
    """
    if not candles:
        return MarketContext(
            "off_hours", "LOW", _SPREAD_PCT["LOW"], "STALE", "No candles supplied."
        )
    last_ts = candles[-1].timestamp
    session = session_for(last_ts)
    liquidity = _SESSION_LIQUIDITY[session]
    reference = now or last_ts
    if reference - last_ts > STALE_AFTER:
        quality: DataQuality = "STALE"
        note = f"Newest bar is {reference - last_ts} old."
    elif len(candles) < MIN_BARS:
        quality = "DEGRADED"
        note = f"Only {len(candles)} bars; {MIN_BARS} required."
    elif _has_gap(candles, calendar):
        quality = "DEGRADED"
        note = "Gap or out-of-order bars in the series."
    else:
        quality = "OK"
        note = "Series complete."
    return MarketContext(session, liquidity, _SPREAD_PCT[liquidity], quality, note)


def is_market_closure(prev: datetime, cur: datetime, calendar: MarketCalendar) -> bool:
    """True if the time between two consecutive bars is a scheduled closure, not lost data.

    Timestamps should be UTC. Broker server time (often UTC+2/+3) still works for the
    weekend rule, because the close and the reopen stay on Fri–Sun / Sat–Mon either way.
    """
    if calendar == "24x7":
        return False
    step = cur - prev
    weekend = prev.weekday() in (4, 5, 6) and cur.weekday() in (5, 6, 0) and step <= MAX_WEEKEND_GAP
    if weekend:
        return True
    if step <= MAX_HOLIDAY_GAP:
        day = prev.date()
        while day <= cur.date():
            if (day.month, day.day) in _HOLIDAYS:
                return True
            day += timedelta(days=1)
    return False


def _has_gap(candles: Sequence[MarketCandle], calendar: MarketCalendar = "24x7") -> bool:
    for prev, cur in zip(candles[-MIN_BARS:-1], candles[-MIN_BARS + 1 :], strict=False):
        step = cur.timestamp - prev.timestamp
        if step <= timedelta(0):
            return True
        if step > BAR_INTERVAL * 1.5 and not is_market_closure(
            prev.timestamp, cur.timestamp, calendar
        ):
            return True
    return False
