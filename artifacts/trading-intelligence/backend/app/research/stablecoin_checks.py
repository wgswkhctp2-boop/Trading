"""Attempts to break the stablecoin rule (offline).

    python -m app.research.stablecoin_checks

The questions and pass marks were committed before the first run, in
docs/research/2027-01-stablecoins.md.
"""

import random
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from itertools import product
from statistics import correlation

from app.domain.schemas import MarketCandle
from app.research.binance_history import load
from app.research.slow_trend import SHIFTS, luck, simulate
from app.research.stablecoin_study import (
    BOTH,
    LAG,
    LAST,
    MAX_LUCK,
    MONDAY,
    PERIODS,
    WINDOW,
    load_supply,
    positions,
)

FIRST = date(2018, 10, 1)  # the first full month with both coins
PRICE_FIRST = date(2018, 3, 1)  # 200 days of prices before FIRST
WHOLE = ("2019..2026-05", (datetime(2019, 1, 1, tzinfo=UTC), datetime(2026, 5, 23, tzinfo=UTC)))
GRID = list(product((14, 30, 45, 60, 90), (0.0, 0.5, 1.0, 2.0)))
TREND = 200


def average_position(days: Sequence[date], supply: Sequence[float]) -> list[float]:
    every = [positions(days, supply, window, percent) for window, percent in GRID]
    return [sum(column) / len(GRID) for column in zip(*every, strict=True)]


def drawdown_luck(opens: Sequence[float], held: Sequence[float], seed: int = 1) -> float:
    """Share of random time shifts with a drawdown no larger than the real one."""
    actual = simulate(opens, held).max_drawdown_pct
    rng = random.Random(seed)
    hits = 0
    for _ in range(SHIFTS):
        k = rng.randrange(30, len(held) - 30)
        hits += simulate(opens, [*held[k:], *held[:k]]).max_drawdown_pct <= actual
    return (hits + 1) / (SHIFTS + 1)


def effect_within_trend(
    returns: Sequence[float], signal: Sequence[int], trend: Sequence[bool]
) -> float:
    """Signal-on minus signal-off mean return, compared only inside the same trend state."""
    total = weight = 0.0
    for state in (True, False):
        on = [r for r, s, t in zip(returns, signal, trend, strict=True) if t == state and s]
        off = [r for r, s, t in zip(returns, signal, trend, strict=True) if t == state and not s]
        if on and off:
            w = len(on) * len(off) / (len(on) + len(off))
            total += w * (sum(on) / len(on) - sum(off) / len(off))
            weight += w
    return total / weight if weight else 0.0


def effect_luck(returns: Sequence[float], signal: Sequence[int], trend: Sequence[bool]) -> float:
    """Share of all time shifts (at least 4 weeks) of the signal with at least the same effect."""
    actual = effect_within_trend(returns, signal, trend)
    shifts = range(4, len(signal) - 3)
    hits = sum(
        effect_within_trend(returns, [*signal[k:], *signal[:k]], trend) >= actual for k in shifts
    )
    return (hits + 1) / (len(shifts) + 1)


def in_period(candles: Sequence[MarketCandle], span: tuple[datetime, datetime]) -> list[int]:
    return [i for i, c in enumerate(candles) if span[0] <= c.timestamp <= span[1]]


def main() -> None:
    def prices(symbol: str) -> list[MarketCandle]:
        candles = [c for c in load("1d", PRICE_FIRST, LAST, symbol) if c.timestamp.date() <= LAST]
        if len(candles) != (LAST - PRICE_FIRST).days + 1:
            raise RuntimeError(f"{symbol}: missing days")
        return candles

    history = {symbol: prices(symbol) for symbol in ("BTCUSDT", "ETHUSDT")}
    skip = (FIRST - PRICE_FIRST).days
    days = [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]
    coins = [load_supply(coin) for coin in BOTH]
    supply = [sum(coin[d] for coin in coins) for d in days]
    rule, grid = positions(days, supply), average_position(days, supply)
    passed = {}

    eth_ok = []
    for symbol, full in history.items():
        candles = full[skip:]
        opens = [c.open for c in candles]
        for name, held_all in (("30d > 1%", rule), ("average of 20", grid)):
            for period, span in [*PERIODS.items(), WHOLE]:
                index = in_period(candles, span)
                window, held = [opens[i] for i in index], [held_all[i] for i in index[:-1]]
                hold, r = simulate(window, [1] * len(held)), simulate(window, held)
                p = luck(window, held)
                line = (
                    f"{symbol} {name:14}{period:14} total {r.total_pct:5.0f}% "
                    f"(hold {hold.total_pct:5.0f}%)  DD {r.max_drawdown_pct:3.0f}% "
                    f"({hold.max_drawdown_pct:3.0f}%)  Sharpe {r.sharpe:.2f} ({hold.sharpe:.2f})  "
                    f"luck {p:.3f}"
                )
                if name == "30d > 1%" and period != WHOLE[0]:
                    d = drawdown_luck(window, held)
                    line += f"  DD luck {d:.3f}"
                    if symbol == "ETHUSDT":
                        eth_ok.append(r.sharpe > hold.sharpe and p < MAX_LUCK)
                    else:
                        passed.setdefault("4 drawdown", []).append(d < MAX_LUCK)
                if symbol == "BTCUSDT" and name != "30d > 1%" and period == WHOLE[0]:
                    passed["2 settings"] = [p < MAX_LUCK]
                print(line)
        print()
    passed["1 ETH"] = eth_ok

    full = history["BTCUSDT"]
    candles = full[skip:]
    opens, closes = [c.open for c in candles], [c.close for c in full]
    for period, span in [*PERIODS.items(), WHOLE]:
        index = in_period(candles, span)
        weeks = [i for i in index if days[i].weekday() == MONDAY and i + 7 <= index[-1]]
        returns = [(opens[i + 7] / opens[i] - 1) * 100 for i in weeks]
        signal = [rule[i] for i in weeks]
        # Trend known at Monday's open: Sunday's close against the 200 closes ending on Sunday.
        trend = [
            closes[i + skip - 1] > sum(closes[i + skip - TREND : i + skip]) / TREND for i in weeks
        ]
        effect, p = effect_within_trend(returns, signal, trend), effect_luck(returns, signal, trend)
        print(f"{period}: effect within trend {effect:+.2f}% a week, luck {p:.3f}")
        for state, on in product((True, False), (1, 0)):
            cell = [
                r for r, s, t in zip(returns, signal, trend, strict=True) if (t, s) == (state, on)
            ]
            mean = f"{sum(cell) / len(cell):+.2f}%" if cell else "-"
            print(
                f"   price {'above' if state else 'below'} 200d, signal {on}: {mean} ({len(cell)})"
            )
        if period == WHOLE[0]:
            passed["3 not just trend"] = [effect > 0 and p < MAX_LUCK]

    print("\ncorrelation of 30-day supply growth with the BTC return of the 30 days")
    for period, span in [*PERIODS.items(), WHOLE]:
        index = [i for i in in_period(candles, span) if i + WINDOW < len(opens)]
        growth = [supply[i - LAG] / supply[i - LAG - WINDOW] - 1 for i in index]
        before = [opens[i] / opens[i - WINDOW] - 1 for i in index]
        after = [opens[i + WINDOW] / opens[i] - 1 for i in index]
        print(
            f"   {period}: before {correlation(growth, before):+.2f}, "
            f"after {correlation(growth, after):+.2f}"
        )

    print()
    for name, results in sorted(passed.items()):
        print(f"{name}: {'PASS' if all(results) else 'FAIL'} {results}")


if __name__ == "__main__":
    main()
