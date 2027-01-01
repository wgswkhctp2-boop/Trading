"""Does growing stablecoin supply lead BTC? (offline)

    python -m app.research.stablecoin_study

The rule, periods and pass mark were committed before the first run, in
docs/research/2027-01-stablecoins.md. Supply for day D is published on D+1, so a position
opened on Monday uses data up to Saturday.
"""

import csv
import hashlib
import io
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.research.binance_history import CACHE, _get, load
from app.research.slow_trend import COST_PER_SIDE, luck, simulate

# One fixed version of https://github.com/coinmetrics/data, so the result can be repeated.
ARCHIVE = (
    "https://raw.githubusercontent.com/coinmetrics/data/f1a36afb962731c387bb03982758ab0103063da5"
)
SHA256 = {
    "usdt": "bc6cec81ee5958009964d9fbb0f81f75f590869a7aabe2add5abcd10ced32b39",
    "usdc": "6851af28f5e3f2f205090631063b969708c9d1135535a6d8cc085e2ed2932af2",
}
FIRST, LAST = date(2018, 10, 1), date(2026, 5, 23)
PERIODS = {
    "2019..2022": (datetime(2019, 1, 1, tzinfo=UTC), datetime(2023, 1, 1, tzinfo=UTC)),
    "2023..2026-05": (datetime(2023, 1, 1, tzinfo=UTC), datetime(2026, 5, 23, tzinfo=UTC)),
}
WINDOW, THRESHOLD = 30, 1.0
LAG = 2  # from the last supply day used to the open that trades on it
MONDAY = 0
MAX_LUCK = 0.05
BOTH = ("usdt", "usdc")
# (coins, days, % growth); reported only, they do not affect the verdict.
SENSITIVITY = [(BOTH, 30, 0.0), (BOTH, 30, 2.0), (BOTH, 14, 1.0), (BOTH, 60, 1.0)]
SENSITIVITY += [(("usdt",), WINDOW, THRESHOLD)]


def parse_supply(text: str) -> dict[date, float]:
    rows = csv.DictReader(io.StringIO(text))
    return {date.fromisoformat(r["time"]): float(r["SplyCur"]) for r in rows if r["SplyCur"]}


def load_supply(coin: str) -> dict[date, float]:
    path = CACHE.parent / "coinmetrics" / f"{coin}-{SHA256[coin][:12]}.csv"
    body = path.read_bytes() if path.exists() else _get(f"{ARCHIVE}/csv/{coin}.csv")
    if hashlib.sha256(body).hexdigest() != SHA256[coin]:
        raise RuntimeError(f"{coin}.csv: checksum mismatch")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return parse_supply(body.decode())


def positions(
    days: Sequence[date],
    supply: Sequence[float],
    window: int = WINDOW,
    percent: float = THRESHOLD,
    lag: int = LAG,
) -> list[int]:
    """1 = long from this day's open to the next. Changes only on Mondays."""
    out, held = [0] * len(days), 0
    for i in range(window + lag, len(days)):
        if days[i].weekday() == MONDAY:
            growth = (supply[i - lag] / supply[i - lag - window] - 1) * 100
            held = int(growth > percent)
        out[i] = held
    return out


def weekly_returns(
    opens: Sequence[float], days: Sequence[date], held: Sequence[int], index: Sequence[int]
) -> tuple[list[float], list[float]]:
    """% return from Monday to Monday with the signal on, and with it off."""
    on_off: tuple[list[float], list[float]] = ([], [])
    for i in index:
        if days[i].weekday() == MONDAY and i + 7 <= index[-1]:
            on_off[0 if held[i] else 1].append((opens[i + 7] / opens[i] - 1) * 100)
    return on_off


def main() -> None:
    candles = [c for c in load("1d", FIRST, LAST) if c.timestamp.date() <= LAST]
    days = [c.timestamp.date() for c in candles]
    if days != [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]:
        raise RuntimeError("missing days in the price history")
    coins = {coin: load_supply(coin) for coin in BOTH}  # a missing day raises KeyError below
    opens = [c.open for c in candles]

    passed = []
    for period, (start, end) in PERIODS.items():
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        window = [opens[i] for i in index]
        print(f"\n{period}: {len(index) - 1} days, cost {COST_PER_SIDE:.2%} per side")
        print(
            f"{'rule':28}{'total':>8}{'max DD':>8}{'Sharpe':>8}{'no cost':>9}"
            f"{'trades/y':>9}{'invested':>9}{'luck':>7}"
        )
        hold = simulate(window, [1] * (len(index) - 1))
        free = simulate(window, [1] * (len(index) - 1), cost=0)
        print(
            f"{'buy and hold':28}{hold.total_pct:7.0f}%{hold.max_drawdown_pct:7.0f}%"
            f"{hold.sharpe:8.2f}{free.total_pct:8.0f}%"
        )
        main_rule = (BOTH, WINDOW, THRESHOLD)
        for rule in [main_rule, *SENSITIVITY]:
            names, span, percent = rule
            supply = [sum(coins[n][d] for n in names) for d in days]
            series = positions(days, supply, span, percent)
            held = [series[i] for i in index[:-1]]
            r, free = simulate(window, held), simulate(window, held, cost=0)
            chance = luck(window, held)
            name = f"{'+'.join(names)} {span}d > {percent:g}%"
            if rule == main_rule:
                passed.append(r.sharpe > hold.sharpe and chance < MAX_LUCK)
                on, off = weekly_returns(opens, days, series, index)
                name += " *"
            print(
                f"{name:28}{r.total_pct:7.0f}%{r.max_drawdown_pct:7.0f}%{r.sharpe:8.2f}"
                f"{free.total_pct:8.0f}%{r.trades_per_year:9.1f}{r.invested_pct:8.0f}%{chance:7.2f}"
            )
        print(
            f"weekly return: {sum(on) / len(on):+.2f}% in {len(on)} weeks with the signal on, "
            f"{sum(off) / len(off):+.2f}% in {len(off)} weeks off"
        )
    print(f"\n* pre-registered rule: {'PASS' if all(passed) else 'NO EVIDENCE'} {passed}")


if __name__ == "__main__":
    main()
