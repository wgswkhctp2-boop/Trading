"""Does fading the crowd during a volatility squeeze make money on BTC? (offline)

    python -m app.research.squeeze_study

RULE, FIXED BEFORE THE FIRST RUN
- Squeeze: 20-day stdev of daily log returns is below the 25th percentile of its previous 365 days.
- Crowded longs: 3-day funding above the 80th percentile of its previous 365 days AND open interest
  (in BTC) higher than 7 days ago. Crowded shorts: funding below the 20th percentile, same OI test.
- Both true at the close of day D: trade against the crowd at the open of D+1, hold 7 days, then
  close. Signals during an open trade are ignored. No leverage, no stop.
- Funding is paid or received on the position.
- Cost: 0% entry (maker), 0.14% exit (0.09% taker + 0.05% slippage). Every entry is assumed to
  fill, which flatters the result. Also shown: no cost, and 0.45% per side as in earlier studies.
- Periods: 2021-2023 and 2024 to 2026-11.
- PASS only if, in both periods, the average net trade is above 0 and luck is below 0.05.
  Luck = share of 2000 random time shifts of the same positions with at least the same mean return.
- Everything else printed is information only.
Open interest comes from Binance's daily metrics files, which start in September 2020.
"""

import csv
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np

from app.research.binance_history import _file, load, load_funding

FIRST, LAST = date(2019, 1, 1), date(2026, 11, 30)
PERIODS = {
    "2021-2023": (date(2021, 1, 1), date(2024, 1, 1)),
    "2024-2026-11": (date(2024, 1, 1), date(2026, 11, 30)),
}
OI_START = date(2020, 9, 1)
BACK, SHIFTS = 365, 2000
COSTS = {"no cost": (0, 0), "maker in, taker out": (0, 0.0014), "0.45% per side": (0.0045, 0.0045)}
MAIN_COST = "maker in, taker out"
# name: (squeeze percentile or None, funding tail, hold days, use OI); only the first decides.
RULES = {
    "main rule *": (25, 20, 7, True),
    "hold 3 days": (25, 20, 3, True),
    "hold 14 days": (25, 20, 14, True),
    "looser squeeze (p40)": (40, 20, 7, True),
    "tighter crowd (p10/p90)": (25, 10, 7, True),
    "without open interest": (25, 20, 7, False),
    "crowd only, no squeeze": (None, 20, 7, True),
}


def open_interest(days: list[date]) -> np.ndarray:
    """Last positive open interest of each UTC day, in BTC; NaN if there is none."""
    out = np.full(len(days), np.nan)
    wanted = [i for i, d in enumerate(days) if d >= OI_START]
    with ThreadPoolExecutor(16) as pool:
        files = pool.map(
            lambda i: _file("futures/um/daily/metrics/BTCUSDT", f"BTCUSDT-metrics-{days[i]}.zip"),
            wanted,
        )
        bodies = list(files)
    for i, body in zip(wanted, bodies, strict=True):
        d = days[i]
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            rows = csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode()))
            good = [
                (r["create_time"], float(r["sum_open_interest"]))
                for r in rows
                if r["create_time"][:10] == str(d) and float(r["sum_open_interest"] or 0) > 0
            ]
        if good:
            out[i] = max(good)[1]
    return out


def limits(x: np.ndarray, q: float) -> np.ndarray:
    """Percentile of the BACK days before each day, excluding the day itself."""
    out = np.full(len(x), np.nan)
    for i in range(BACK, len(x)):
        out[i] = np.percentile(x[i - BACK : i], q)  # NaN if any input is NaN
    return out


def signals(vol, funding3, oi, squeeze, tail, use_oi) -> np.ndarray:
    """-1 = fade crowded longs, +1 = fade crowded shorts, known at the close of the day."""
    rising = np.zeros(len(oi), bool)
    rising[7:] = oi[7:] > oi[:-7]
    ok = rising if use_oi else np.ones(len(oi), bool)
    if squeeze is not None:
        ok = ok & (vol < limits(vol, squeeze))
    side = np.zeros(len(vol), int)
    side[ok & (funding3 > limits(funding3, 100 - tail))] = -1
    side[ok & (funding3 < limits(funding3, tail))] = 1
    return side


def trades(signal: np.ndarray, start: int, end: int, hold: int) -> list[tuple[int, int, int]]:
    """(entry open, exit open, side) with every trade inside opens[start..end]."""
    out, i = [], start
    while i + hold <= end:
        if i > 0 and signal[i - 1]:
            out.append((i, i + hold, int(signal[i - 1])))
            i += hold
        else:
            i += 1
    return out


def trade_return(opens, funding, t, cost) -> float:
    a, b, side = t
    return side * (opens[b] / opens[a] - 1) - side * funding[a:b].sum() - cost[0] - cost[1]


def luck(opens, funding, done, start, end, seed=1) -> float:
    """Shift all trades together around the period; costs are equal so they cancel out."""
    daily = opens[start + 1 : end + 1] / opens[start:end] - 1 - funding[start:end]
    held = np.zeros(end - start)
    for a, b, side in done:
        held[a - start : b - start] = side
    actual, rng = (held * daily).mean(), np.random.default_rng(seed)
    shifts = rng.integers(30, len(held) - 30, SHIFTS)
    hits = sum((np.roll(held, k) * daily).mean() >= actual for k in shifts)
    return (hits + 1) / (SHIFTS + 1)


def prepare(last: date = LAST) -> tuple[list[date], dict[str, np.ndarray]]:
    """Daily opens, 20-day volatility, funding, 3-day funding and open interest."""
    candles = load("1d", FIRST, last)
    days = [c.timestamp.date() for c in candles]
    if days != [FIRST + timedelta(days=i) for i in range((last - FIRST).days + 1)]:
        raise RuntimeError("missing price days")
    logs = np.diff(np.log([c.close for c in candles]), prepend=np.nan)
    funding = np.full(len(days), np.nan)
    at = {d: i for i, d in enumerate(days)}
    for time, rate in load_funding(date(2020, 1, 1), last):
        i = at[time.date()]
        funding[i] = np.nan_to_num(funding[i]) + rate
    every = range(len(days))
    return days, {
        "opens": np.array([c.open for c in candles]),
        "vol": np.array([logs[i - 19 : i + 1].std() if i >= 20 else np.nan for i in every]),
        "funding": funding,
        "funding3": np.array([funding[max(0, i - 2) : i + 1].sum() for i in every]),
        "oi": open_interest(days),
    }


def main() -> None:
    days, x = prepare()
    opens, vol, funding, funding3, oi = (
        x[k] for k in ("opens", "vol", "funding", "funding3", "oi")
    )
    at = {d: i for i, d in enumerate(days)}
    verdict = []
    for period, (first, last) in PERIODS.items():
        s, e = at[first], at[last]
        print(f"\n{period}   buy and hold {opens[e] / opens[s] - 1:+.0%}")
        for name, (squeeze, tail, hold, use_oi) in RULES.items():
            done = trades(signals(vol, funding3, oi, squeeze, tail, use_oi), s, e, hold)
            if not done:
                print(f"{name:26} no trades")
                continue
            r = {
                k: np.array([trade_return(opens, funding, t, c) for t in done])
                for k, c in COSTS.items()
            }
            main_, p = r[MAIN_COST], luck(opens, funding, done, s, e)
            print(
                f"{name:26}n={len(done):3} (short {sum(t[2] < 0 for t in done):2}) "
                f"win {(main_ > 0).mean():4.0%} avg {main_.mean():+6.2%} "
                f"total {np.prod(1 + main_) - 1:+5.0%} luck {p:.2f} | avg no cost "
                f"{r['no cost'].mean():+.2%}, 0.45%/side {r['0.45% per side'].mean():+.2%}"
            )
            if name.endswith("*"):
                verdict.append(bool(main_.mean() > 0 and p < 0.05))
                for a, b, side in done:
                    print(
                        f"    {days[a]} {'SHORT' if side < 0 else 'LONG ':5} "
                        f"{trade_return(opens, funding, (a, b, side), COSTS[MAIN_COST]):+.1%}"
                    )
        tight = vol < limits(vol, 25)
        move = {
            k: [abs(opens[i + 8] / opens[i + 1] - 1) for i in range(s, e - 7) if tight[i] == k]
            for k in (True, False)
        }
        print(
            f"squeeze check, average 7-day move either way: {np.mean(move[True]):.1%} after "
            f"{len(move[True])} tight days, {np.mean(move[False]):.1%} after "
            f"{len(move[False])} others"
        )
    print("\nVERDICT:", "PASS" if all(verdict) else "NO EVIDENCE", verdict)


if __name__ == "__main__":
    main()
