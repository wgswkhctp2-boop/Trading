"""Does any of the four 15m signals predict BTC? (offline; about 2 minutes on 4 cores)

    python -m app.research.signal_study

Every closed bar since 2022 gets the project's own signals and engine decision. Each entry
fills at the next open and leaves by the project's stop, target or time exit; one position at a
time per signal. Results are gross, in basis points of price; costs are shown next to them.
RiskGate limits are not applied, so that a losing streak does not cut the sample short.
"""

import math
import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date
from multiprocessing import Pool

from app.analytics import compute
from app.decision.engine import WEIGHTS, RuleDecisionEngine
from app.decision.exits import MAX_HOLD_BARS, STOP_ATR, TARGET_R
from app.domain.schemas import AccountState, MarketCandle
from app.paper.models import BrokerConfig
from app.research.backtest import WINDOW
from app.research.binance_history import load

FIRST, LAST = date(2021, 12, 1), date(2026, 11, 30)
PERIODS = {"2022-24": (2022, 2024), "2025-26": (2025, 2026)}
COST_BPS = float(2 * (BrokerConfig.fee_rate + BrokerConfig.slippage_rate)) * 1e4
SIGN = {"LONG": 1, "SHORT": -1, "NEUTRAL": 0, "ENTER_LONG": 1, "ENTER_SHORT": -1, "HOLD": 0}
ENGINES = {"engine": RuleDecisionEngine()} | {
    f"without {name}": RuleDecisionEngine({k: w for k, w in WEIGHTS.items() if k != name})
    for name in WEIGHTS
}
_ACCOUNT = AccountState(
    currency="USD", equity=100_000, dayPnlPercent=0, openRiskPercent=0, openPositions=0
)
_candles: list[MarketCandle] = []


def _init(candles: list[MarketCandle]) -> None:
    global _candles
    _candles = candles


def evaluate(span: tuple[int, int]) -> list[dict]:
    """Direction (+1, -1 or 0) of every signal and engine variant on bars [start, stop)."""
    rows = []
    for i in range(*span):
        report = compute(_candles[i - WINDOW + 1 : i + 1], "BTCUSD", f"study-{i}")
        row: dict = {"i": i, "atr": report.regime.atrPct}
        for s in report.signals:
            usable = s.regimeOk and s.conviction > 0 and s.dataQuality == "OK"
            row[s.agentId] = SIGN[s.direction] if usable else 0
        for name, engine in ENGINES.items():
            decision = engine.decide(report.signals, report.regime, report.volatility, _ACCOUNT)
            row[name] = SIGN[decision.action]
        rows.append(row)
    return rows


def trade(candles: Sequence[MarketCandle], i: int, side: int, atr_pct: float) -> tuple[int, float]:
    """Enter at the open of bar i+1. Returns (exit bar, gross result in bps)."""
    entry = candles[i + 1].open
    distance = max(atr_pct / 100 * candles[i].close * STOP_ATR, entry * 1e-5)
    stop, target = entry - side * distance, entry + side * TARGET_R * distance
    last = i + MAX_HOLD_BARS
    price = candles[last].close
    for j in range(i + 1, last + 1):
        bar = candles[j]
        worst, best = (bar.low, bar.high) if side > 0 else (bar.high, bar.low)
        if (worst - stop) * side <= 0:  # the stop counts first; a gap fills at the open
            price, last = (min(bar.open, stop) if side > 0 else max(bar.open, stop)), j
            break
        if (best - target) * side >= 0:
            price, last = target, j
            break
    return last, side * (price - entry) / entry * 1e4


def clustered(by_day: dict[date, list[float]]) -> tuple[int, float, float]:
    """(count, mean, t). Trades of one day are treated as one cluster, not as independent."""
    n = sum(map(len, by_day.values()))
    if n < 2:
        return n, 0.0, 0.0
    mean = sum(map(sum, by_day.values())) / n
    se = math.sqrt(sum((sum(v) - mean * len(v)) ** 2 for v in by_day.values())) / n
    return n, mean, mean / se if se else 0.0


def run(
    candles: Sequence[MarketCandle],
    rows: Iterable[dict],
    side_of: Callable[[dict], int],
    years: tuple[int, int],
) -> tuple[int, float, float]:
    by_day: dict[date, list[float]] = defaultdict(list)
    free_from = 0
    for row in rows:
        i = row["i"]
        if i < free_from or not years[0] <= candles[i].timestamp.year <= years[1]:
            continue
        side = side_of(row)
        if not side:
            continue
        free_from, result = trade(candles, i, side, row["atr"])
        by_day[candles[i + 1].timestamp.date()].append(result)
    return clustered(by_day)


def main() -> None:
    candles = load("15m", FIRST, LAST)
    start = next(i for i, c in enumerate(candles) if c.timestamp.year == 2022)
    stop = len(candles) - MAX_HOLD_BARS
    spans = [(a, min(a + 1000, stop)) for a in range(start, stop, 1000)]
    with Pool(initializer=_init, initargs=(candles,)) as pool:
        rows = [row for part in pool.imap(evaluate, spans) for row in part]

    print(f"{len(rows)} bars; round-trip cost {COST_BPS:.0f} bps")
    print(f"{'signal':28}{'period':9}{'trades':>7}{'gross bps':>11}{'t':>6}{'net bps':>9}")
    for name in [*WEIGHTS, *ENGINES]:
        for period, years in PERIODS.items():
            n, mean, t = run(candles, rows, lambda row, k=name: row[k], years)
            print(f"{name:28}{period:9}{n:7}{mean:11.2f}{t:6.1f}{mean - COST_BPS:9.1f}")

    def oracle(row: dict) -> int:
        i = row["i"]
        up = candles[i + MAX_HOLD_BARS].close > candles[i + 1].open
        return (1 if up else -1) if row["engine"] else 0

    noise = random.Random(1)

    def right_53_percent(row: dict) -> int:
        return oracle(row) * (1 if noise.random() < 0.53 else -1)

    for period, years in PERIODS.items():
        rng = random.Random(1)
        coin = [
            run(candles, rows, lambda row, r=rng: row["engine"] and r.choice((-1, 1)), years)[1]
            for _ in range(20)
        ]
        print(f"control: random direction    {period}  gross {sum(coin) / 20:6.2f} bps")
        for label, side_of in (("right 53% of the time", right_53_percent), ("oracle", oracle)):
            _, mean, t = run(candles, rows, side_of, years)
            print(f"control: {label:22}{period}  gross {mean:6.2f} bps, t {t:.1f}")


if __name__ == "__main__":
    main()
