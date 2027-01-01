"""Pure feature calculations on OHLC series.

Every function here is deterministic and side-effect free: the same candles always give the
same numbers. Series functions return a list aligned with the input (``None`` until enough
history exists); ``compute_features`` bundles the latest values the analytics modules use.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.schemas import MarketCandle

EMA_FAST = 20
EMA_SLOW = 50
ADX_PERIOD = 14
ATR_PERIOD = 14
ROC_PERIOD = 10
VOL_PERIOD = 20
BAND_PERIOD = 20
BAND_STDDEV = 2.0
RANK_LOOKBACK = 100
SWING_LOOKBACK = 20

# Fewer bars than this and the slow EMA / ADX are not meaningful.
MIN_BARS = EMA_SLOW + ADX_PERIOD


def ema(values: Sequence[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    alpha = 2.0 / (period + 1)
    prev = seed
    for i in range(period, len(values)):
        prev = alpha * values[i] + (1 - alpha) * prev
        out[i] = prev
    return out


def true_ranges(candles: Sequence[MarketCandle]) -> list[float]:
    out: list[float] = []
    for i, c in enumerate(candles):
        if i == 0:
            out.append(c.high - c.low)
        else:
            prev_close = candles[i - 1].close
            out.append(max(c.high - c.low, abs(c.high - prev_close), abs(c.low - prev_close)))
    return out


def _wilder(values: Sequence[float], period: int, start: int = 0) -> list[float | None]:
    """Wilder smoothing of ``values[start:]``, aligned to the full input."""
    out: list[float | None] = [None] * len(values)
    first = start + period - 1
    if len(values) <= first:
        return out
    prev = sum(values[start : first + 1]) / period
    out[first] = prev
    for i in range(first + 1, len(values)):
        prev = (prev * (period - 1) + values[i]) / period
        out[i] = prev
    return out


def atr(candles: Sequence[MarketCandle], period: int = ATR_PERIOD) -> list[float | None]:
    return _wilder(true_ranges(candles), period)


def adx(
    candles: Sequence[MarketCandle], period: int = ADX_PERIOD
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Return (ADX, +DI, -DI) series."""
    n = len(candles)
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up = candles[i].high - candles[i - 1].high
        down = candles[i - 1].low - candles[i].low
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
    tr = true_ranges(candles)
    tr_s = _wilder(tr, period, start=1)
    plus_s = _wilder(plus_dm, period, start=1)
    minus_s = _wilder(minus_dm, period, start=1)

    plus_di: list[float | None] = [None] * n
    minus_di: list[float | None] = [None] * n
    dx: list[float] = [0.0] * n
    first_dx: int | None = None
    for i in range(n):
        t, p, m = tr_s[i], plus_s[i], minus_s[i]
        if t is None or p is None or m is None:
            continue
        pdi = 100 * p / t if t > 0 else 0.0
        mdi = 100 * m / t if t > 0 else 0.0
        plus_di[i], minus_di[i] = pdi, mdi
        total = pdi + mdi
        dx[i] = 100 * abs(pdi - mdi) / total if total > 0 else 0.0
        if first_dx is None:
            first_dx = i
    adx_series: list[float | None] = [None] * n
    if first_dx is not None:
        adx_series = _wilder(dx, period, start=first_dx)
    return adx_series, plus_di, minus_di


def roc(values: Sequence[float], period: int = ROC_PERIOD) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    for i in range(period, len(values)):
        base = values[i - period]
        out[i] = (values[i] - base) / base * 100 if base else 0.0
    return out


def _stdev(values: Sequence[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def realized_vol(closes: Sequence[float], period: int = VOL_PERIOD) -> list[float | None]:
    """Standard deviation of log returns over ``period`` bars, in percent per bar."""
    out: list[float | None] = [None] * len(closes)
    rets = [0.0] + [
        math.log(closes[i] / closes[i - 1]) if closes[i - 1] > 0 and closes[i] > 0 else 0.0
        for i in range(1, len(closes))
    ]
    for i in range(period, len(closes)):
        out[i] = _stdev(rets[i - period + 1 : i + 1]) * 100
    return out


def bollinger(
    closes: Sequence[float], period: int = BAND_PERIOD, k: float = BAND_STDDEV
) -> tuple[list[float | None], list[float | None], list[float | None], list[float | None]]:
    """Return (middle, upper, lower, width%) series."""
    n = len(closes)
    mid: list[float | None] = [None] * n
    up: list[float | None] = [None] * n
    lo: list[float | None] = [None] * n
    width: list[float | None] = [None] * n
    for i in range(period - 1, n):
        window = closes[i - period + 1 : i + 1]
        m = sum(window) / period
        sd = _stdev(window)
        mid[i], up[i], lo[i] = m, m + k * sd, m - k * sd
        width[i] = (2 * k * sd) / m * 100 if m else 0.0
    return mid, up, lo, width


def percentile_rank(history: Sequence[float], value: float) -> float:
    """Share of ``history`` at or below ``value``, 0..100."""
    if not history:
        return 50.0
    return 100.0 * sum(1 for h in history if h <= value) / len(history)


def _tail(series: Sequence[float | None], count: int) -> list[float]:
    return [v for v in series[-count:] if v is not None]


@dataclass(frozen=True)
class Features:
    close: float
    ema_fast: float
    ema_slow: float
    ema_slow_prev: float
    adx: float
    plus_di: float
    minus_di: float
    atr: float
    atr_pct: float
    roc: float
    realized_vol: float
    realized_vol_rank: float
    band_mid: float
    band_upper: float
    band_lower: float
    band_width_pct: float
    band_width_avg: float
    band_width_rank: float
    swing_high: float
    swing_low: float
    prior_swing_high: float
    prior_swing_low: float
    bars: int


def compute_features(candles: Sequence[MarketCandle]) -> Features:
    if len(candles) < MIN_BARS:
        raise ValueError(f"Need at least {MIN_BARS} candles, got {len(candles)}")
    closes = [c.close for c in candles]
    ema_f = ema(closes, EMA_FAST)
    ema_s = ema(closes, EMA_SLOW)
    adx_s, pdi, mdi = adx(candles)
    atr_s = atr(candles)
    roc_s = roc(closes)
    vol_s = realized_vol(closes)
    mid, up, lo, width = bollinger(closes)

    def last(series: Sequence[float | None]) -> float:
        value = series[-1]
        if value is None:
            raise ValueError("Insufficient history for feature")
        return value

    vol_hist = _tail(vol_s, RANK_LOOKBACK)
    width_hist = _tail(width, RANK_LOOKBACK)
    width_recent = _tail(width, BAND_PERIOD)
    recent = candles[-SWING_LOOKBACK:]
    prior = candles[-2 * SWING_LOOKBACK : -SWING_LOOKBACK] or recent
    close = closes[-1]
    atr_last = last(atr_s)
    ema_slow_prev = ema_s[-6] if len(ema_s) >= 6 and ema_s[-6] is not None else last(ema_s)
    return Features(
        close=close,
        ema_fast=last(ema_f),
        ema_slow=last(ema_s),
        ema_slow_prev=ema_slow_prev,
        adx=last(adx_s),
        plus_di=last(pdi),
        minus_di=last(mdi),
        atr=atr_last,
        atr_pct=atr_last / close * 100 if close else 0.0,
        roc=last(roc_s),
        realized_vol=last(vol_s),
        realized_vol_rank=percentile_rank(vol_hist, last(vol_s)),
        band_mid=last(mid),
        band_upper=last(up),
        band_lower=last(lo),
        band_width_pct=last(width),
        band_width_avg=sum(width_recent) / len(width_recent),
        band_width_rank=percentile_rank(width_hist, last(width)),
        swing_high=max(c.high for c in recent),
        swing_low=min(c.low for c in recent),
        prior_swing_high=max(c.high for c in prior),
        prior_swing_low=min(c.low for c in prior),
        bars=len(candles),
    )
