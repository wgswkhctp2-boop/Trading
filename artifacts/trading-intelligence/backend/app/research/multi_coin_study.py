"""Five classic strategies across many coins (Binance USDT perpetuals), offline.

    python -m app.research.multi_coin_study

RULES, FIXED BEFORE THE FIRST RUN
- Universe, rebuilt every Monday: the 30 coins with the highest dollar volume over the last 30 days
  among COINS with at least 60 days of history. COINS includes delisted and collapsed coins. It was
  typed by hand, because the archive's file list was not reachable, so some are missing.
- Signals use data up to Sunday's close. Trades happen at Monday's open and are held one week.
- Long and short positions add up to 100% of the account (no leverage).
  1 trend          long a coin if its 28-day return is above 0, otherwise short (1/volatility size)
  2 trend_long     the same, but cash instead of short
  3 momentum       long the 6 best, short the 6 worst 28-day returns
  4 reversal       long the 6 worst, short the 6 best 7-day returns
  5 funding        long the 6 lowest, short the 6 highest 7-day funding
- Cost: 0.10% of everything bought or sold (fee + slippage). Funding is paid or received.
- Periods: 2021-2023 and 2024 to 2026-11.
- PASS only if the average week after costs is above 0 in both periods AND the return not explained
  by the market (regression on the equal-weight universe) has one-sided p < 0.01 over the full
  period. 0.01 = 0.05 / 5 strategies.
- Everything else printed is information only.
"""

import io
import math
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from app.research.binance_history import ARCHIVE, months

COINS = """BTC ETH BNB XRP ADA SOL DOGE DOT LTC LINK BCH EOS TRX ETC XLM ATOM XMR DASH ZEC XTZ NEO
IOTA ONT QTUM VET THETA ALGO ZIL KNC ZRX COMP OMG KAVA BAND RLC WAVES MKR SNX YFI BAL CRV TRB RUNE
SUSHI EGLD ICX STORJ BLZ UNI AVAX FTM ENJ FLM TOMO REN KSM NEAR AAVE FIL RSR LRC MATIC OCEAN CVC BEL
CTK AXS ALPHA ZEN SKL GRT 1INCH CHZ SAND ANKR BTS LIT UNFI REEF RVN SFP XEM COTI CHR MANA ALICE HBAR
ONE LINA STMX DENT CELR HOT MTL OGN NKN SC DGB 1000SHIB BAKE GTC IOTX AUDIO RAY C98 MASK ATA DYDX
1000XEC GALA CELO AR KLAY ARPA LPT ENS PEOPLE ROSE DUSK FLOW IMX API3 GMT APE WOO JASMY DAR OP INJ
STG SPELL 1000LUNC LUNA2 LUNA LDO CVX ICP APT QNT FET FXS HOOK MAGIC HIGH MINA ASTR AGIX PHB GMX CFX
STX BNX ACH SSV CKB PERP TRU LQTY ID ARB JOE TLM AMB LEVER RDNT HFT XVS BLUR EDU SUI 1000PEPE
1000FLOKI UMA KEY NMR MAV XVG WLD PENDLE ARKM AGLD YGG BNT OXT SEI CYBER ARK FRONT BICO LOOM BIGTIME
ORBS WAXP POLYX GAS POWR TIA CAKE MEME TOKEN BADGER NTRN KAS BEAMX 1000BONK PYTH SUPER USTC ONG ETHW
JTO 1000SATS AUCTION 1000RATS ACE MOVR NFP AI XAI WIF MANTA ONDO LSK ALT JUP ZETA RONIN DYM OM PIXEL
STRK MAVIA GLM PORTAL TON AXL MYRO METIS AEVO VANRY BOME ETHFI ENA W TNSR SAGA TAO OMNI REZ BB NOT
TURBO IO ZK MEW LISTA ZRO RENDER BANANA RARE G SYN POPCAT SUN DOGS MBOX CHESS FLUX POL NEIRO
1000CAT HMSTR CATI EIGEN SCR GOAT MOODENG GRASS DRIFT SWELL ACT PNUT HIPPO 1000X DEGEN BAN AKT SLERF
CHILLGUY MORPHO THE MOVE ME PENGU VIRTUAL SPX FARTCOIN AIXBT USUAL KMNO CGPT HIVE DEXE PHA GRIFFAIN
AI16Z ZEREBRO BIO COOKIE ALCH SWARMS SONIC D PROMPT S SOLV ARC AVAAI TRUMP MELANIA PLUME VINE ANIME
VVV JELLYJELLY BERA TST LAYER HEI B3 IP KAITO RED ELX NIL BMT MUBARAK FORM BROCCOLI714 TUT SIREN
BANANAS31 PARTI NEWT WCT INIT SIGN SYRUP HAEDAL NXPC SOPH HOME RESOLV SAHARA H HYPE PUMP ERA CC
TREE PROVE WLFI LINEA OPEN HOLO AVNT ASTER XPL MIRA EDEN 2Z ZORA ENSO EUL KITE MON BARD
RNDR SRM FTT BTT 1000BTTC COCOS HNT RAD STRAX MDT BLUEBIRD DEFI SXP AKRO KEEP NU TORN""".split()
FIRST, LAST = date(2020, 6, 1), date(2026, 11, 30)
PERIODS = {
    "2021-2023": ("2021-01-04", "2024-01-01"),
    "2024-2026-11": ("2024-01-01", "2026-11-30"),
}
COST, TOP, SIDE = 0.001, 30, 6
CACHE = Path("data/binance_multi")


def fetch(kind: str, coin: str, month: str) -> bytes | None:
    """One monthly file, or None if the coin was not listed then. ZIP files carry a CRC check."""
    name = f"{coin}USDT-{'1d' if kind == 'klines' else 'fundingRate'}-{month}.zip"
    path = CACHE / name
    if path.exists():
        return path.read_bytes() or None
    sub = "1d/" if kind == "klines" else ""
    url = f"{ARCHIVE}/data/futures/um/monthly/{kind}/{coin}USDT/{sub}{name}"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                body = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = b""
                break
            if e.code < 500:
                raise
        except OSError:
            pass
        if attempt == 4:
            raise RuntimeError(url)
    # A missing recent month may still be published, so only old gaps are remembered.
    if body or month < f"{date.today() - timedelta(days=100):%Y-%m}":
        path.write_bytes(body)
    return body or None


def frame(body: bytes, columns: list[int]) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        raw = pd.read_csv(io.BytesIO(z.read(z.namelist()[0])), header=None, dtype=str)
    raw = raw[raw[0].str.isdigit()][columns].astype(float)
    return raw.set_index(pd.to_datetime(raw[0], unit="ms").dt.floor("D")).drop(columns=0)


def download(last: date = LAST) -> dict[str, pd.DataFrame]:
    """Tables of open, close, dollar volume and funding: one row per day, one column per coin."""
    CACHE.mkdir(parents=True, exist_ok=True)
    jobs = [(c, m) for c in dict.fromkeys(COINS) for m in months(FIRST, last)]
    with ThreadPoolExecutor(48) as pool:
        bars = list(pool.map(lambda j: fetch("klines", *j), jobs))
        listed = [j for j, b in zip(jobs, bars, strict=True) if b]
        rates = list(pool.map(lambda j: fetch("fundingRate", *j), listed))
    parts: dict[str, dict[str, list]] = {k: {} for k in ("open", "close", "volume", "funding")}
    for (coin, _), body in zip(jobs, bars, strict=True):
        if body:
            f = frame(body, [0, 1, 4, 7])
            for key, col in (("open", 1), ("close", 4), ("volume", 7)):
                parts[key].setdefault(coin, []).append(f[col])
    for (coin, _), body in zip(listed, rates, strict=True):
        if body:
            f = frame(body, [0, 2])
            parts["funding"].setdefault(coin, []).append(f[2].groupby(level=0).sum())
    index = pd.date_range(FIRST, last)
    return {
        k: pd.DataFrame({c: pd.concat(s) for c, s in v.items()}).reindex(index)
        for k, v in parts.items()
    }


def equal_sides(score: pd.Series, side: int = SIDE) -> pd.Series:
    """Long the ``side`` highest scores and short the lowest, equal sizes, 100% in total."""
    ranked = score.dropna().sort_values(kind="stable")
    w = pd.Series(0.0, ranked.index)
    w.iloc[-side:], w.iloc[:side] = 0.5 / side, -0.5 / side
    return w


def universe(close: pd.DataFrame, volume: pd.DataFrame, top: int = TOP, history: int = 60):
    """The most traded coins with enough history, known at the last row."""
    seen = close.columns[close.iloc[-history:].notna().all() & (volume.iloc[-1] > 0)]
    return volume[seen].iloc[-30:].sum().nlargest(top).index


def weights(close: pd.DataFrame, volume: pd.DataFrame, funding: pd.DataFrame) -> dict:
    """Target weights from history up to and including the last row."""
    coins = universe(close, volume)
    c = close[coins]
    r28, r7 = c.iloc[-1] / c.iloc[-29] - 1, c.iloc[-1] / c.iloc[-8] - 1
    size = 1 / np.log(c.iloc[-29:]).diff().std()
    size /= size.sum()
    return {
        "trend": size * np.where(r28 > 0, 1, -1),
        "trend_long": size * (r28 > 0),
        "momentum": equal_sides(r28),
        "reversal": equal_sides(-r7),
        "funding": equal_sides(-funding.reindex(columns=coins).iloc[-7:].sum(min_count=7)),
        "market": pd.Series(1 / len(coins), coins),
    }


def simulate(d: dict[str, pd.DataFrame], pick=weights) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Weekly returns before costs, and turnover. ``pick`` turns history into target weights."""
    opens, close = d["open"], d["close"]
    last_price = close.ffill()
    mondays = pd.date_range(PERIODS["2021-2023"][0], opens.index[-1], freq="W-MON")
    gross, turnover, old = [], [], {}
    for now, nxt in zip(mondays[:-1], mondays[1:], strict=True):
        past = slice(None, now - pd.Timedelta(days=1))
        targets = pick(close.loc[past], d["volume"].loc[past], d["funding"].loc[past])
        # A coin that stops trading is closed at its last price.
        exit_ = opens.loc[nxt].fillna(last_price.loc[nxt])
        move = exit_ / opens.loc[now] - 1
        paid = d["funding"].loc[now : nxt - pd.Timedelta(days=1)].sum()
        g, t = {}, {}
        for name, w in targets.items():
            w = w[opens.loc[now, w.index].notna()]
            pnl = w * move[w.index]
            g[name] = pnl.sum() - (w * paid.reindex(w.index).fillna(0)).sum()
            t[name] = w.sub(old.get(name, pd.Series(dtype=float)), fill_value=0).abs().sum()
            old[name] = (w + pnl) / (1 + g[name])
        gross.append(g)
        turnover.append(t)
    return pd.DataFrame(gross, mondays[:-1]), pd.DataFrame(turnover, mondays[:-1])


def alpha(y: pd.Series, market: pd.Series) -> tuple[float, float, float]:
    """Weekly return not explained by the market, its one-sided p (normal), and the beta."""
    x = np.column_stack([np.ones(len(y)), market])
    b, *_ = np.linalg.lstsq(x, y, rcond=None)
    e = y - x @ b
    # Errors robust to changing volatility.
    inv = np.linalg.inv(x.T @ x)
    se = math.sqrt((inv @ (x.T * (e.to_numpy() ** 2)) @ x @ inv)[0, 0])
    return b[0], 0.5 * math.erfc(b[0] / se / math.sqrt(2)), b[1]


def main() -> None:
    d = download()
    print("coins with data:", d["close"].shape[1])
    gross, turnover = simulate(d)
    net = gross - COST * turnover
    for period, (a, b) in PERIODS.items():
        part = (net.index >= a) & (net.index < b)
        print(f"\n{period} ({part.sum()} weeks)")
        for s in net:
            n, equity = net.loc[part, s], (1 + net.loc[part, s]).cumprod()
            drop = 1 - (equity / equity.cummax().clip(lower=1)).min()
            print(
                f"{s:11} total {equity.iloc[-1] - 1:+6.0%}  worst drop {drop:4.0%}  "
                f"Sharpe {n.mean() / n.std() * 52**0.5:+5.2f}  avg week {n.mean():+.2%}  "
                f"no cost {gross.loc[part, s].mean():+.2%}  "
                f"turnover {turnover.loc[part, s].mean():.0%}"
            )
    print("\nfull period, beyond the market")
    for s in net.columns.drop("market"):
        both = all(
            net.loc[(net.index >= a) & (net.index < b), s].mean() > 0 for a, b in PERIODS.values()
        )
        extra, p, beta = alpha(net[s], net["market"])
        print(
            f"{s:11} {extra:+.2%} a week, p {p:.3f}, beta {beta:+.2f}  "
            f"{'PASS' if both and p < 0.01 else 'no evidence'}"
        )
    net.to_csv(CACHE / "weekly_net.csv")
    print("\nby year")
    print(((1 + net).groupby(net.index.year).prod() - 1).map("{:+.0%}".format).to_string())


if __name__ == "__main__":
    main()
