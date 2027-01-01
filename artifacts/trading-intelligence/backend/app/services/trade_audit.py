"""Audit of an uploaded trade history: what is left after costs, and could it be luck?

Pure functions on the text of a CSV file; nothing is stored. The question asked of the data is
whether the average trade, net of costs, differs from zero:
- trades opened on the same UTC day are one cluster, because they are rarely independent;
- the chance figure flips the sign of whole days at random (two-sided);
- the 95% range resamples whole days with replacement.
A verdict other than "not distinguishable" needs both to agree.
"""

import csv
import io
import math
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.data.csv_candles import _parse_iso
from app.domain.schemas import AuditEquityPoint, TradeAuditInput, TradeAuditReport

MAX_TRADES = 10_000
MIN_TRADES = 30
MIN_DAYS = 10
RESAMPLES = 2000
SIGNIFICANCE = 0.05
MAX_CURVE_POINTS = 500
SHOWN_ERRORS = 5

_ALIASES = {
    "opened_at": {"opened_at", "openedat", "open_time", "entry_time", "opened"},
    "closed_at": {"closed_at", "closedat", "close_time", "exit_time", "closed"},
    "side": {"side", "direction", "type"},
    "quantity": {"quantity", "qty", "size", "amount"},
    "entry_price": {"entry_price", "entryprice", "entry", "open_price"},
    "exit_price": {"exit_price", "exitprice", "exit", "close_price"},
    "symbol": {"symbol", "instrument", "pair", "ticker"},
    "fee": {"fee", "fees", "commission"},
}
_OPTIONAL = {"symbol", "fee"}
_SIDES = {"long": 1, "buy": 1, "short": -1, "sell": -1}


class TradeFileError(ValueError):
    """The file cannot be audited. The message is shown to the user."""


@dataclass(frozen=True)
class AuditedTrade:
    opened_at: datetime
    closed_at: datetime
    symbol: str
    side: int
    notional: float
    entry: float
    exit: float
    gross: float
    fee: float

    @property
    def net(self) -> float:
        return self.gross - self.fee

    @property
    def net_bps(self) -> float:
        return self.net / self.notional * 1e4


def parse_trades(text: str, fee_percent_per_side: float) -> list[AuditedTrade]:
    """All rows or none: a skipped losing trade would change the answer."""
    lines = [line for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if len(lines) < 2:
        raise TradeFileError("The file has no trades. It needs a header row and one row per trade.")
    if len(lines) - 1 > MAX_TRADES:
        raise TradeFileError(f"The file has more than {MAX_TRADES:,} trades.")
    delimiter = max(",;\t", key=lines[0].count)
    header, *rows = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)
    names = [cell.strip().lower().replace(" ", "_") for cell in header]
    columns: dict[str, int] = {}
    for field, aliases in _ALIASES.items():
        found = [i for i, name in enumerate(names) if name in aliases]
        if len(found) > 1:
            raise TradeFileError(f"More than one column could be '{field}'. Keep only one.")
        if found:
            columns[field] = found[0]
    missing = [field for field in _ALIASES if field not in columns and field not in _OPTIONAL]
    if missing:
        raise TradeFileError(f"Missing columns: {', '.join(missing)}.")

    trades, errors = [], []
    for number, row in enumerate(rows, start=1):
        try:
            trades.append(_parse_row(row, columns, delimiter, fee_percent_per_side))
        except (ValueError, IndexError, OverflowError) as error:
            reason = "too few columns" if isinstance(error, IndexError) else str(error)
            errors.append(f"trade {number}: {reason}")
    if errors:
        more = f" (and {len(errors) - SHOWN_ERRORS} more)" if len(errors) > SHOWN_ERRORS else ""
        raise TradeFileError(
            f"{len(errors)} of {len(rows)} trades could not be read, so nothing was calculated. "
            + "; ".join(errors[:SHOWN_ERRORS])
            + more
        )
    return sorted(trades, key=lambda t: t.closed_at)


def _parse_row(
    row: list[str], columns: dict[str, int], delimiter: str, fee_percent: float
) -> AuditedTrade:
    def cell(field: str) -> str:
        return row[columns[field]].strip() if field in columns else ""

    def number(field: str) -> float:
        text = cell(field)
        if delimiter != "," and "." not in text:
            text = text.replace(",", ".")  # decimal comma
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"{field} is not a number") from None
        if not math.isfinite(value):
            raise ValueError(f"{field} is not a finite number")
        return value

    def moment(field: str) -> datetime:
        try:
            value = _parse_iso(cell(field))
        except ValueError:
            raise ValueError(f"{field} is not a date and time") from None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    side = _SIDES.get(cell("side").lower())
    if side is None:
        raise ValueError("side must be long, short, buy or sell")
    quantity, entry, exit_ = number("quantity"), number("entry_price"), number("exit_price")
    if min(quantity, entry, exit_) <= 0:
        raise ValueError("quantity and prices must be above zero")
    opened, closed = moment("opened_at"), moment("closed_at")
    if closed < opened:
        raise ValueError("closed_at is before opened_at")
    # The recorded fee may be written as a negative cash flow; a cost is a cost.
    fee = abs(number("fee")) if cell("fee") else quantity * (entry + exit_) * fee_percent / 100
    return AuditedTrade(
        opened_at=opened,
        closed_at=closed,
        symbol=cell("symbol").upper(),
        side=side,
        notional=quantity * entry,
        entry=entry,
        exit=exit_,
        gross=(exit_ - entry) * quantity * side,
        fee=fee,
    )


def _chance_and_range(trades: list[AuditedTrade]) -> tuple[float, float, float, int]:
    """(two-sided chance 0..1, low bps, high bps, number of days)."""
    days: dict[date, list[float]] = defaultdict(list)
    for t in trades:
        days[t.opened_at.date()].append(t.net_bps)
    clusters = [(sum(v), len(v)) for v in days.values()]
    sums = [total for total, _ in clusters]
    actual = abs(sum(sums)) * (1 - 1e-12)  # ties count as "at least as extreme"
    rng = random.Random(1)  # the same file always gives the same report
    hits = 0
    means = []
    for _ in range(RESAMPLES):
        signs = rng.getrandbits(len(sums))
        flipped = sum(s if signs >> i & 1 else -s for i, s in enumerate(sums))
        hits += abs(flipped) >= actual
        sample = rng.choices(clusters, k=len(clusters))
        means.append(sum(s for s, _ in sample) / sum(n for _, n in sample))
    means.sort()
    low, high = means[int(0.025 * RESAMPLES)], means[int(0.975 * RESAMPLES) - 1]
    return (hits + 1) / (RESAMPLES + 1), low, high, len(clusters)


def _curve(trades: list[AuditedTrade], start: float) -> list[AuditEquityPoint]:
    gross = net = start
    points = [AuditEquityPoint(timestamp=trades[0].opened_at, beforeCosts=start, afterCosts=start)]
    for t in trades:
        gross += t.gross
        net += t.net
        points.append(AuditEquityPoint(timestamp=t.closed_at, beforeCosts=gross, afterCosts=net))
    step = math.ceil(len(points) / MAX_CURVE_POINTS)
    return points if step == 1 else [*points[:-1:step], points[-1]]


def audit(request: TradeAuditInput) -> TradeAuditReport:
    trades = parse_trades(request.csv, request.feePercentPerSide)
    start = request.startingBalance
    n = len(trades)
    gross, costs = sum(t.gross for t in trades), sum(t.fee for t in trades)
    net = gross - costs
    average = sum(t.net_bps for t in trades) / n
    chance, low, high, days = _chance_and_range(trades)

    balance = peak = start
    drawdown = largest = 0.0
    ruined = False
    for t in trades:
        if balance > 0:
            largest = max(largest, t.notional / balance)
        balance += t.net
        ruined = ruined or balance <= 0
        peak = max(peak, balance)
        drawdown = max(drawdown, (peak - balance) / peak * 100)

    if n < MIN_TRADES or days < MIN_DAYS:
        verdict = "TOO_FEW_TRADES"
    elif chance <= SIGNIFICANCE and low > 0:
        verdict = "PROFIT_BEYOND_CHANCE"
    elif chance <= SIGNIFICANCE and high < 0:
        verdict = "LOSS_BEYOND_CHANCE"
    else:
        verdict = "NOT_DISTINGUISHABLE"

    wins = [t.net for t in trades if t.net > 0]
    losses = -sum(t.net for t in trades if t.net < 0)
    best = max(t.net for t in trades)
    symbols = {t.symbol for t in trades}
    first, last = min(trades, key=lambda t: t.opened_at), trades[-1]
    market = (
        (last.exit / first.entry - 1) * 100 if len(symbols) == 1 and "" not in symbols else None
    )
    long_share = sum(t.side > 0 for t in trades) / n

    warnings = []
    if ruined:
        warnings.append(
            "The balance reaches zero along the way, so later trades could not have been made "
            "with this starting balance. Check the starting balance."
        )
    if net > 0 and net - best <= 0:
        warnings.append("Without the single best trade, the result is not a profit.")
    if len(wins) / n >= 0.9:
        warnings.append(
            "Almost every trade wins. Methods like this often lose rarely but heavily, and such a "
            "loss may not have happened yet. The chance figure cannot see that."
        )
    if net * average < 0:
        warnings.append(
            "The money result and the average trade point in opposite directions: the total "
            "depends on a few large positions."
        )
    if largest > 1.05 and not ruined:
        warnings.append(
            f"The largest position was {largest:.1f}x the balance, so leverage was used. "
            "Funding costs are not included unless your fee column contains them."
        )
    if max(long_share, 1 - long_share) >= 0.9:
        side = "long" if long_share >= 0.5 else "short"
        warnings.append(
            f"Almost all trades are {side}. Part of the result may simply be the market's "
            "direction, not timing."
        )
    if any(b.opened_at < a.closed_at for a, b in _neighbours(trades)):
        warnings.append(
            "Some trades overlap in time. Losses that were open at the same moment are not "
            "visible in the drawdown."
        )
    if any(t.closed_at - t.opened_at > timedelta(days=1) for t in trades):
        warnings.append(
            "Some trades last longer than a day. Trades from different days may then share the "
            "same market move, which makes the chance figure look better than it is."
        )
    return TradeAuditReport(
        verdict=verdict,
        tradesCount=n,
        tradingDays=days,
        firstTradeAt=first.opened_at,
        lastTradeAt=last.closed_at,
        grossPnl=gross,
        costs=costs,
        netPnl=net,
        startingBalance=start,
        finalBalance=start + net,
        netReturnPercent=net / start * 100,
        winRate=len(wins) / n * 100,
        profitFactor=sum(wins) / losses if losses > 0 else None,
        maxDrawdownPercent=drawdown,
        averageGrossBps=sum(t.gross / t.notional for t in trades) / n * 1e4,
        averageNetBps=average,
        averageNetLowBps=low,
        averageNetHighBps=high,
        chancePercent=chance * 100,
        netPnlWithoutBestTrade=net - best,
        marketChangePercent=market,
        warnings=warnings,
        equityCurve=_curve(trades, start),
    )


def _neighbours(trades: list[AuditedTrade]):
    ordered = sorted(trades, key=lambda t: t.opened_at)
    return zip(ordered, ordered[1:], strict=False)
