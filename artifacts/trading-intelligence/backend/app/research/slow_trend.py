"""Slow trend rules on daily BTC candles against buy and hold (offline).

    python -m app.research.slow_trend

The rules and periods were fixed before the first run. Each rule decides once a week, on the
Sunday close, and trades at Monday's open. Costs are the paper broker's fee and slippage.
Shorts carry no funding or borrowing cost here, which flatters the long/short variants.
"""

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.domain.schemas import MarketCandle
from app.paper.models import BrokerConfig
from app.research.binance_history import load

FIRST, LAST = date(2017, 9, 1), date(2026, 11, 30)
PERIODS = {
    "2018-07..2022": (datetime(2018, 7, 2, tzinfo=UTC), datetime(2023, 1, 2, tzinfo=UTC)),
    "2023..2026-11": (datetime(2023, 1, 2, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC)),
}
WARMUP = 200
COST_PER_SIDE = float(BrokerConfig.fee_rate + BrokerConfig.slippage_rate)
SUNDAY = 6
SHIFTS = 2000

# (candles up to and including the decision bar, position now) -> True if the trend is up
Rule = Callable[[Sequence[MarketCandle], bool], bool]


def _mean_close(candles: Sequence[MarketCandle], days: int) -> float:
    return sum(c.close for c in candles[-days:]) / days


def above_average(days: int) -> Rule:
    return lambda h, _: h[-1].close > _mean_close(h, days)


def average_cross(fast: int, slow: int) -> Rule:
    return lambda h, _: _mean_close(h, fast) > _mean_close(h, slow)


def momentum(days: int) -> Rule:
    return lambda h, _: h[-1].close > h[-1 - days].close


def breakout(entry: int, exit_: int) -> Rule:
    def rule(h: Sequence[MarketCandle], up: bool) -> bool:
        if up:
            return h[-1].close >= min(c.low for c in h[-1 - exit_ : -1])
        return h[-1].close > max(c.high for c in h[-1 - entry : -1])

    return rule


RULES: dict[str, Rule] = {
    "above 200-day average": above_average(200),
    "50 over 200-day average": average_cross(50, 200),
    "90-day momentum": momentum(90),
    "55/20-day breakout": breakout(55, 20),
}
# Neighbouring settings: a real effect should not depend on one lucky number.
SENSITIVITY: dict[str, Rule] = {
    **{f"above {n}-day average": above_average(n) for n in (100, 150, 199)},
    **{f"{n}-day momentum": momentum(n) for n in (30, 60, 120, 180)},
}


def positions(candles: Sequence[MarketCandle], rule: Rule, down: int = 0) -> list[int]:
    """Position held from each bar's open to the next open: 1 in an uptrend, else ``down``."""
    out = [0] * len(candles)
    up, held = False, 0
    for i in range(WARMUP, len(candles)):
        previous = candles[i - 1]
        if previous.timestamp.weekday() == SUNDAY:
            up = rule(candles[i - WARMUP : i], up)
            held = 1 if up else down
        out[i] = held
    return out


@dataclass(frozen=True)
class Result:
    total_pct: float
    yearly_pct: float
    max_drawdown_pct: float
    sharpe: float
    trades_per_year: float
    invested_pct: float


def simulate(opens: Sequence[float], held: Sequence[int], cost: float = COST_PER_SIDE) -> Result:
    """``held[i]`` applies from opens[i] to opens[i+1]; the last position is closed at the end."""
    equity = peak = 1.0
    drawdown, turnover, current = 0.0, 0, 0
    returns = []
    for i, target in enumerate(held):
        before = equity
        change = abs(target - current)
        equity *= 1 - cost * change
        turnover += change
        current = target
        equity *= 1 + target * (opens[i + 1] / opens[i] - 1)
        if i == len(held) - 1:
            equity *= 1 - cost * abs(current)
            turnover += abs(current)
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        returns.append(equity / before - 1)
    years = len(held) / 365.25
    mean = sum(returns) / len(returns)
    deviation = math.sqrt(sum((r - mean) ** 2 for r in returns) / len(returns))
    return Result(
        total_pct=(equity - 1) * 100,
        yearly_pct=(equity ** (1 / years) - 1) * 100,
        max_drawdown_pct=drawdown * 100,
        sharpe=mean / deviation * math.sqrt(365.25) if deviation else 0.0,
        trades_per_year=turnover / 2 / years,
        invested_pct=sum(map(abs, held)) / len(held) * 100,
    )


def luck(opens: Sequence[float], held: Sequence[int], seed: int = 1) -> float:
    """Share of random time shifts of the same positions with at least the same Sharpe ratio.

    A shift keeps the number and length of the trades and only breaks their timing.
    """
    actual = simulate(opens, held).sharpe
    rng = random.Random(seed)
    hits = 0
    for _ in range(SHIFTS):
        k = rng.randrange(30, len(held) - 30)
        hits += simulate(opens, [*held[k:], *held[:k]]).sharpe >= actual
    return (hits + 1) / (SHIFTS + 1)


def main() -> None:
    candles = load("1d", FIRST, LAST)
    variants = {name: positions(candles, rule) for name, rule in RULES.items()}
    variants |= {f"{name}, short": positions(candles, rule, -1) for name, rule in RULES.items()}
    nearby = {name: positions(candles, rule) for name, rule in SENSITIVITY.items()}
    for period, (start, end) in PERIODS.items():
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        opens = [candles[i].open for i in index]
        print(f"\n{period}: {len(index) - 1} days, cost {COST_PER_SIDE:.2%} per side")
        print(
            f"{'rule':32}{'total':>8}{'yearly':>8}{'max DD':>8}{'Sharpe':>8}"
            f"{'trades/y':>9}{'invested':>9}{'luck':>7}"
        )
        table = {"buy and hold": [1] * len(candles)} | variants | nearby
        for name, series in table.items():
            held = [series[i] for i in index[:-1]]
            r = simulate(opens, held)
            chance = f"{luck(opens, held):7.2f}" if name in variants else f"{'-':>7}"
            print(
                f"{name:32}{r.total_pct:7.0f}%{r.yearly_pct:7.0f}%{r.max_drawdown_pct:7.0f}%"
                f"{r.sharpe:8.2f}{r.trades_per_year:9.1f}{r.invested_pct:8.0f}%{chance}"
            )


if __name__ == "__main__":
    main()
