"""Does buying when several daily signals agree beat holding BTC? (offline)

    python -m app.research.consensus_study

The rule, periods and pass mark were written down before the first run, in
docs/research/2027-01-consensus.md.
"""

from datetime import UTC, date, datetime, timedelta

from app.analytics.daily import HISTORY_DAYS, position, votes
from app.research.binance_history import load, load_days
from app.research.slow_trend import above_average, luck, positions, simulate

FIRST, LAST = date(2017, 9, 1), date(2026, 12, 30)
PERIODS = {
    "2018-07..2022": (datetime(2018, 7, 2, tzinfo=UTC), datetime(2023, 1, 1, tzinfo=UTC)),
    "2023..2026-12": (datetime(2023, 1, 1, tzinfo=UTC), datetime(2026, 12, 30, tzinfo=UTC)),
}
MAX_LUCK = 0.05
# name: (enter at, leave at, weekly); only the first decides the verdict.
RULES = {
    "3 of 4, out at 1 *": (3, 1, False),
    "2 of 4, out at 1": (2, 1, False),
    "4 of 4, out at 1": (4, 1, False),
    "3 of 4, out at 2": (3, 2, False),
    "3 of 4, out at 1, weekly": (3, 1, True),
}


def series(counts: list[int | None], days: list[date], rule: tuple[int, int, bool]) -> list[int]:
    """1 = long from this day's open to the next, decided on the counts of the day before."""
    enter, leave, weekly = rule
    out, held = [0] * len(counts), False
    for i in range(1, len(counts)):
        known = counts[i - 1]
        if known is not None and (not weekly or days[i].weekday() == 0):
            held = position(known, held, enter, leave)
        out[i] = int(held)
    return out


def main() -> None:
    passed = []
    for symbol in ("BTCUSDT", "ETHUSDT"):
        candles = load("1d", FIRST, date(2026, 11, 30), symbol)
        candles += load_days(date(2026, 12, 1), LAST, symbol)
        days = [c.timestamp.date() for c in candles]
        if days != [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]:
            raise RuntimeError(f"{symbol}: missing days")
        counts: list[int | None] = [
            sum(votes(candles[i + 1 - HISTORY_DAYS : i + 1]).values())
            if i + 1 >= HISTORY_DAYS
            else None
            for i in range(len(candles))
        ]
        table = {"buy and hold": [1] * len(candles)}
        table |= {name: series(counts, days, rule) for name, rule in RULES.items()}
        table["100-day average, weekly"] = positions(candles, above_average(100))
        for period, (start, end) in PERIODS.items():
            index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
            opens = [candles[i].open for i in index]
            hold = simulate(opens, [1] * (len(index) - 1))
            print(f"\n{symbol} {period}")
            print(
                f"{'rule':27}{'total':>7}{'max DD':>8}{'Sharpe':>8}{'trades/y':>9}"
                f"{'invested':>9}{'luck':>7}"
            )
            for name, whole in table.items():
                held = [whole[i] for i in index[:-1]]
                r = simulate(opens, held)
                chance = luck(opens, held) if name != "buy and hold" else None
                if name.endswith("*") and symbol == "BTCUSDT":
                    passed.append(r.sharpe > hold.sharpe and chance < MAX_LUCK)
                print(
                    f"{name:27}{r.total_pct:6.0f}%{r.max_drawdown_pct:7.0f}%{r.sharpe:8.2f}"
                    f"{r.trades_per_year:9.1f}{r.invested_pct:8.0f}%"
                    + (f"{chance:7.2f}" if chance is not None else f"{'-':>7}")
                )
        today = votes(candles[-HISTORY_DAYS:])
        print(f"{symbol} on {days[-1]}: {sum(today.values())} of 4 agree {today}")
    print(f"\n* pre-registered rule: {'PASS' if all(passed) else 'NO EVIDENCE'} {passed}")


if __name__ == "__main__":
    main()
