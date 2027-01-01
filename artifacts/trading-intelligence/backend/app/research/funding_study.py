"""Does stepping aside after very high funding beat holding BTC? (offline)

    python -m app.research.funding_study

The rule, periods and pass mark were written down before the first run, in
docs/research/2027-01-funding.md. A signal on day D uses only settlements from day D and
earlier, and is traded at the open of day D+1.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.research.binance_history import load, load_funding
from app.research.slow_trend import COST_PER_SIDE, luck, simulate

FIRST, LAST = date(2020, 1, 1), date(2026, 11, 30)
PERIODS = {
    "2021..2023": (datetime(2021, 1, 1, tzinfo=UTC), datetime(2024, 1, 1, tzinfo=UTC)),
    "2024..2026-11": (datetime(2024, 1, 1, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC)),
}
LOOKBACK, PERCENTILE, DAYS_OUT = 365, 90, 7
MAX_LUCK = 0.05
# (percentile, days out); reported only, they do not affect the verdict.
SENSITIVITY = [(80, 7), (95, 7), (90, 3), (90, 14)]


def daily_funding(rows: Sequence[tuple[datetime, float]]) -> dict[date, float]:
    total: dict[date, float] = defaultdict(float)
    for time, rate in rows:
        total[time.date()] += rate
    return dict(total)


def signals(funding: Sequence[float], percentile: int = PERCENTILE) -> list[bool]:
    """True if the day's funding is strictly above the percentile of the LOOKBACK days before."""
    out = [False] * len(funding)
    for i in range(LOOKBACK, len(funding)):
        past = sorted(funding[i - LOOKBACK : i])
        out[i] = funding[i] > past[LOOKBACK * percentile // 100]
    return out


def positions(signal: Sequence[bool], days_out: int = DAYS_OUT) -> list[int]:
    """1 = long from this day's open to the next; 0 if any of the last ``days_out`` days fired."""
    return [0 if any(signal[max(0, i - days_out) : i]) else 1 for i in range(len(signal))]


def forward_returns(
    opens: Sequence[float], signal: Sequence[bool], index: Sequence[int], days: int = DAYS_OUT
) -> tuple[list[float], list[float]]:
    """% return over the days after a signal day, and after every other day."""
    after: tuple[list[float], list[float]] = ([], [])
    for i in index:
        if i + 1 + days <= index[-1]:
            after[0 if signal[i] else 1].append((opens[i + 1 + days] / opens[i + 1] - 1) * 100)
    return after


def main() -> None:
    candles = load("1d", FIRST, LAST)
    by_day = daily_funding(load_funding(FIRST, LAST))
    days = [c.timestamp.date() for c in candles]
    expected = [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]
    if days != expected or sorted(by_day) != expected:
        raise RuntimeError("missing days in the price or funding history")
    funding = [by_day[d] for d in days]
    opens = [c.open for c in candles]

    passed = []
    for period, (start, end) in PERIODS.items():
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        window = [opens[i] for i in index]
        print(f"\n{period}: {len(index) - 1} days, cost {COST_PER_SIDE:.2%} per side")
        print(
            f"{'rule':24}{'total':>8}{'max DD':>8}{'Sharpe':>8}{'no cost':>9}"
            f"{'trades/y':>9}{'invested':>9}{'luck':>7}"
        )
        hold = simulate(window, [1] * (len(index) - 1))
        for percentile, out in [(None, 0), (PERCENTILE, DAYS_OUT), *SENSITIVITY]:
            if percentile is None:
                name, held = "buy and hold", [1] * (len(index) - 1)
            else:
                name = f"p{percentile}, out {out} days"
                series = positions(signals(funding, percentile), out)
                held = [series[i] for i in index[:-1]]
            r, free = simulate(window, held), simulate(window, held, cost=0)
            chance = luck(window, held) if percentile else None
            if (percentile, out) == (PERCENTILE, DAYS_OUT):
                passed.append(r.sharpe > hold.sharpe and chance < MAX_LUCK)
                name += " *"
            print(
                f"{name:24}{r.total_pct:7.0f}%{r.max_drawdown_pct:7.0f}%{r.sharpe:8.2f}"
                f"{free.total_pct:8.0f}%{r.trades_per_year:9.1f}{r.invested_pct:8.0f}%"
                + (f"{chance:7.2f}" if chance is not None else f"{'-':>7}")
            )
        high, other = forward_returns(opens, signals(funding), index)
        print(
            f"next {DAYS_OUT} days: {sum(high) / len(high):+.2f}% after {len(high)} signal days, "
            f"{sum(other) / len(other):+.2f}% after {len(other)} other days"
        )
    print(f"\n* pre-registered rule: {'PASS' if all(passed) else 'NO EVIDENCE'} {passed}")


if __name__ == "__main__":
    main()
