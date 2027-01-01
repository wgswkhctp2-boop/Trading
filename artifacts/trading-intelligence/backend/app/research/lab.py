"""Pattern lab: one runner for every strategy setup in app/research/setups/ (offline).

    python -m app.research.lab list
    python -m app.research.lab run                 # every setup
    python -m app.research.lab run trend_both      # one or more by name

A setup is a small TOML file. To try a new idea, copy one, change it and run it.

PASS needs a positive total after costs in both test periods AND a chance of luck below
0.05 / number of setups, so the bar rises with every idea added. Weeks after FROZEN were not
seen when the first setups were written. They are shown separately and are the fairest test.
"""

import argparse
import tomllib
import urllib.error
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from app.research import multi_coin_study as multi
from app.research import squeeze_study as squeeze
from app.research.binance_history import SYMBOL, _file

SETUPS = Path(__file__).parent / "setups"
FROZEN = date(2026, 11, 30)
SIGNALS = ("trend", "momentum", "reversal", "funding", "blend")
# Building blocks for the "blend" signal. Each is measured per coin over `days` and ranked.
FEATURES = {
    "return": "price change over the period",
    "volatility": "how much the price jumps from day to day",
    "volume_change": "average dollar volume against the twice as long period before",
    "funding": "funding paid by long positions, summed over the period",
    "near_high": "last price as a share of the period's highest close",
}
KEYS = {
    "multi_coin": (
        {"signal", "coins"},
        set(),
        {"per_side"},
    ),
    "btc_squeeze": (
        {"squeeze_percentile", "crowd_tail", "hold_days", "open_interest"},
        set(),
        {"entry", "exit"},
    ),
}


def check(name: str, s: dict) -> dict:
    """Refuse unknown or missing keys: a typo must not quietly test something else."""
    top = {"idea", "status", "engine", "rule", "cost"}
    if set(s) - {"created"} != top or s["engine"] not in KEYS:
        raise ValueError(f"{name}: needs idea, status, engine ({', '.join(KEYS)}), rule and cost")
    needed, optional, cost = KEYS[s["engine"]]
    if s["engine"] == "multi_coin":
        if s["rule"].get("signal") not in SIGNALS:
            raise ValueError(f"{name}: signal must be one of {', '.join(SIGNALS)}")
        extra = {"trend": {"lookback_days", "short"}, "blend": {"parts", "each_side"}}
        needed = needed | extra.get(s["rule"]["signal"], {"lookback_days", "each_side"})
    wrong = (set(s["rule"]) - needed - optional) | (needed - set(s["rule"]))
    wrong |= set(s["cost"]) ^ cost
    if wrong:
        raise ValueError(f"{name}: unknown or missing {', '.join(sorted(wrong))}")
    if s["engine"] == "multi_coin":
        check_values(name, s["rule"])
    return s


def whole(x: object, low: int, high: int) -> bool:
    return type(x) is int and low <= x <= high


def check_values(name: str, rule: dict) -> None:
    ok = whole(rule["coins"], 10, 50)
    if rule["signal"] != "blend":
        ok = ok and whole(rule["lookback_days"], 1, 180)
    if rule["signal"] == "trend":
        ok = ok and type(rule["short"]) is bool
    else:
        ok = ok and whole(rule["each_side"], 2, rule["coins"] // 3)
    if rule["signal"] == "blend":
        parts = rule["parts"]
        ok = ok and isinstance(parts, list) and 1 <= len(parts) <= 3
        for p in parts if ok else []:
            ok = ok and isinstance(p, dict) and set(p) == {"feature", "days", "weight"}
            ok = ok and p["feature"] in FEATURES and type(p["weight"]) in (int, float)
            ok = ok and whole(p["days"], 5 if p["feature"] == "volatility" else 1, 180)
            ok = ok and 0 < abs(p["weight"]) <= 1
    if not ok:
        raise ValueError(f"{name}: a value is out of range")


def feature(kind: str, n: int, close, volume, funding) -> pd.Series:
    """One building block per coin, from history up to and including the last row."""
    if kind == "return":
        return close.iloc[-1] / close.iloc[-1 - n] - 1
    if kind == "volatility":
        return np.log(close.iloc[-n - 1 :]).diff().std()
    if kind == "volume_change":
        return volume.iloc[-n:].mean() / volume.iloc[-3 * n : -n].mean()
    if kind == "funding":
        return funding.iloc[-n:].sum(min_count=n)
    return close.iloc[-1] / close.iloc[-n:].max()


def blend(rule: dict, close, volume, funding) -> pd.Series:
    """Weighted sum of ranks; a positive weight buys coins where the feature is high."""
    score = 0.0
    for p in rule["parts"]:
        value = feature(p["feature"], p["days"], close, volume, funding)
        score = score + p["weight"] * value.rank(pct=True)
    return score


def setups() -> dict[str, dict]:
    return {
        p.stem: check(p.stem, tomllib.loads(p.read_text(encoding="utf-8")))
        for p in sorted(SETUPS.glob("*.toml"))
    }


def target(rule: dict, close, volume, funding) -> pd.Series:
    """Weights for one multi-coin setup from history up to and including the last row."""
    if rule["signal"] == "blend":
        need = max(p["days"] * (3 if p["feature"] == "volume_change" else 1) for p in rule["parts"])
        coins = multi.universe(close, volume, rule["coins"], max(60, need + 1))
        score = blend(rule, close[coins], volume[coins], funding.reindex(columns=coins))
        return multi.equal_sides(score, rule["each_side"])
    n = rule["lookback_days"]
    coins = multi.universe(close, volume, rule["coins"], max(60, n + 1))
    c = close[coins]
    change = c.iloc[-1] / c.iloc[-1 - n] - 1
    if rule["signal"] == "trend":
        size = 1 / np.log(c.iloc[-29:]).diff().std()
        return size / size.sum() * np.where(change > 0, 1, -1 if rule["short"] else 0)
    score = {
        "momentum": lambda: change,
        "reversal": lambda: -change,
        "funding": lambda: -funding.reindex(columns=coins).iloc[-n:].sum(min_count=n),
    }[rule["signal"]]()
    return multi.equal_sides(score, rule["each_side"])


def picker(chosen: dict[str, dict]):
    def pick(close, volume, funding) -> dict[str, pd.Series]:
        out = {k: target(s["rule"], close, volume, funding) for k, s in chosen.items()}
        coins = multi.universe(close, volume)
        return out | {"market": pd.Series(1 / len(coins), coins)}

    return pick


def latest_month_end(today: date | None = None) -> date:
    """End of the newest month for which both prices and funding are published."""
    end = (today or date.today()).replace(day=1) - timedelta(days=1)
    while end > FROZEN:
        try:
            _file(f"spot/monthly/klines/{SYMBOL}/1d", f"{SYMBOL}-1d-{end:%Y-%m}.zip")
            _file(f"futures/um/monthly/klines/{SYMBOL}/1d", f"{SYMBOL}-1d-{end:%Y-%m}.zip")
            _file(
                f"futures/um/monthly/fundingRate/{SYMBOL}", f"{SYMBOL}-fundingRate-{end:%Y-%m}.zip"
            )
            return end
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            end = end.replace(day=1) - timedelta(days=1)
    return FROZEN


def describe(returns: pd.Series) -> dict:
    equity = (1 + returns).cumprod()
    return {
        "total": equity.iloc[-1] - 1,
        "drop": 1 - (equity / equity.cummax().clip(lower=1)).min(),
        "count": len(returns),
    }


def run_multi(chosen: dict[str, dict], last: date) -> dict[str, dict]:
    gross, turnover = multi.simulate(multi.download(last), picker(chosen))
    market = gross["market"] - multi.COST * turnover["market"]
    seen = gross.index < pd.Timestamp(FROZEN)
    results = {}
    for name, s in chosen.items():
        net = gross[name] - s["cost"]["per_side"] * turnover[name]
        parts = [
            describe(net[(net.index >= a) & (net.index < b)]) for a, b in multi.PERIODS.values()
        ]
        # A later idea may already know later prices, so its fresh weeks start when it was written.
        new = net[net.index >= pd.Timestamp(max(FROZEN, s.get("created", FROZEN)))]
        fresh = describe(new) if len(new) else None
        luck = multi.alpha(net[seen], market[seen])[1]
        results[name] = {"parts": parts, "fresh": fresh, "luck": luck}
    return results


def run_squeeze(s: dict, days: list[date], x: dict[str, np.ndarray]) -> dict:
    rule, cost = s["rule"], (s["cost"]["entry"], s["cost"]["exit"])
    signal = squeeze.signals(
        x["vol"], x["funding3"], x["oi"],
        rule["squeeze_percentile"], rule["crowd_tail"], rule["open_interest"],
    )  # fmt: skip
    spans = [*squeeze.PERIODS.values(), (FROZEN, days[-1])]
    parts, chances = [], []
    for first, end in spans:
        a, b = days.index(first), days.index(end)
        done = squeeze.trades(signal, a, b, rule["hold_days"]) if b > a else []
        r = [squeeze.trade_return(x["opens"], x["funding"], t, cost) for t in done]
        parts.append(describe(pd.Series(r)) if r else None)
        if first < FROZEN:
            chance = squeeze.luck(x["opens"], x["funding"], done, a, b) if done else 1.0
            chances.append(chance)
    return {"parts": parts[:2], "fresh": parts[2], "luck": max(chances)}


def passed(result: dict, limit: float) -> bool:
    return all(p and p["total"] > 0 for p in result["parts"]) and result["luck"] < limit


def cell(part: dict | None, empty: str = "no trades") -> str:
    return f"{part['total']:+6.0%} (drop {part['drop']:3.0%})" if part else empty


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the strategy setups on past prices.")
    parser.add_argument("command", choices=["list", "run"])
    parser.add_argument("names", nargs="*", help="setups to run; default: all")
    args = parser.parse_args()
    known = setups()
    if unknown := set(args.names) - set(known):
        parser.error(f"unknown setup: {', '.join(sorted(unknown))}; see `list`")
    chosen = {k: s for k, s in known.items() if not args.names or k in args.names}
    if args.command == "list":
        for name, s in chosen.items():
            print(f"{name:15}{s['status']:10}{s['idea']}")
        return

    last = latest_month_end()
    print(f"Data to {last}. The first run downloads several hundred coins (about 10 minutes).")
    results = {}
    if many := {k: s for k, s in chosen.items() if s["engine"] == "multi_coin"}:
        results |= run_multi(many, last)
    if single := {k: s for k, s in chosen.items() if s["engine"] == "btc_squeeze"}:
        days, x = squeeze.prepare(last)
        results |= {k: run_squeeze(s, days, x) for k, s in single.items()}

    limit = 0.05 / len(known)
    fresh = "none yet"
    print(
        f"\n{'setup':15}{'2021-2023':>20}{'2024-2026-11':>20}{'luck':>7}  verdict      since then"
    )
    for name in chosen:
        r = results[name]
        print(
            f"{name:15}{cell(r['parts'][0]):>20}{cell(r['parts'][1]):>20}{r['luck']:7.3f}  "
            f"{'PASS' if passed(r, limit) else 'no evidence':13}{cell(r['fresh'], fresh)}"
        )
    print(
        f"\nPASS: a gain in both periods and luck below {limit:.3f} (0.05 / {len(known)} setups)."
    )


if __name__ == "__main__":
    main()
