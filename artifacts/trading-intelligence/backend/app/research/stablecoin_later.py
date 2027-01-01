"""The unchanged stablecoin rule on data after 23 May 2026 (offline, needs DefiLlama).

    python -m app.research.stablecoin_later

Rules: docs/research/2027-01-stablecoins.md. DefiLlama may revise its history, so a later run
can differ slightly. Each run downloads the supply again.
"""

import json
from datetime import UTC, date, datetime, timedelta

from app.research.binance_history import _get, load, load_days
from app.research.slow_trend import luck, simulate
from app.research.stablecoin_study import PERIODS, positions

URL = "https://stablecoins.llama.fi/stablecoincharts/all?stablecoin="
COINS = {"usdt": 1, "usdc": 2}
# DefiLlama stamps a day's closing supply with the next date, so 1 here equals LAG = 2 there.
LLAMA_LAG = 1
FIRST, LAST = date(2018, 10, 1), date(2026, 12, 30)
LATER = (
    "after 2026-05-23",
    (datetime(2026, 5, 25, tzinfo=UTC), datetime(2026, 12, 30, tzinfo=UTC)),
)


def parse_llama(body: bytes) -> dict[date, float]:
    return {
        datetime.fromtimestamp(int(row["date"]), UTC).date(): row["totalCirculating"]["peggedUSD"]
        for row in json.loads(body)
        if "peggedUSD" in row["totalCirculating"]
    }


def main() -> None:
    candles = load("1d", FIRST, date(2026, 11, 30)) + load_days(date(2026, 12, 1), LAST)
    days = [c.timestamp.date() for c in candles]
    if days != [FIRST + timedelta(days=i) for i in range((LAST - FIRST).days + 1)]:
        raise RuntimeError("missing days in the price history")
    coins = [parse_llama(_get(f"{URL}{number}")) for number in COINS.values()]
    supply = [sum(coin[d] for coin in coins) for d in days]
    series = positions(days, supply, lag=LLAMA_LAG)
    opens = [c.open for c in candles]
    for period, (start, end) in [*PERIODS.items(), LATER]:
        index = [i for i, c in enumerate(candles) if start <= c.timestamp <= end]
        window, held = [opens[i] for i in index], [series[i] for i in index[:-1]]
        hold, r = simulate(window, [1] * len(held)), simulate(window, held)
        print(
            f"{period:18}total {r.total_pct:5.1f}% (hold {hold.total_pct:5.1f}%)  "
            f"DD {r.max_drawdown_pct:4.1f}% ({hold.max_drawdown_pct:4.1f}%)  "
            f"Sharpe {r.sharpe:5.2f} ({hold.sharpe:5.2f})  invested {r.invested_pct:3.0f}%"
            + ("" if period == LATER[0] else f"  luck {luck(window, held):.3f}")
        )
    good = r.total_pct > hold.total_pct and r.max_drawdown_pct < hold.max_drawdown_pct
    print(f"later data: {'SUPPORTS' if good else 'WEAKENS'} the rule; not proof either way")
    for i in index[:-1]:
        if series[i] != series[i - 1]:
            print(f"   {days[i]}: {'buy' if series[i] else 'sell'} at {opens[i]:.0f}")


if __name__ == "__main__":
    main()
