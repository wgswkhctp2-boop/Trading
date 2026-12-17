"""Trend Hunter: EMA alignment + ADX strength + rate of change (code, not LLM)."""

from datetime import datetime

from app.analytics.context import MarketContext
from app.analytics.features import Features
from app.domain.schemas import Invalidation, RegimeMap, Signal

MODULE_ID = "trend-hunter"
MODULE_VERSION = "trend/1.0.0"

ADX_FLOOR = 15.0
ADX_SPAN = 25.0


def signal(
    f: Features, regime: RegimeMap, ctx: MarketContext, symbol: str, cycle_id: str, ts: datetime
) -> Signal:
    long_ok = f.ema_fast > f.ema_slow and f.close > f.ema_fast and f.roc > 0
    short_ok = f.ema_fast < f.ema_slow and f.close < f.ema_fast and f.roc < 0
    strength = max(0.0, min(1.0, (f.adx - ADX_FLOOR) / ADX_SPAN))

    if long_ok or short_ok:
        direction = "LONG" if long_ok else "SHORT"
        di_agrees = (f.plus_di > f.minus_di) if long_ok else (f.minus_di > f.plus_di)
        conviction = strength * (1.0 if di_agrees else 0.6)
        # A trend signal is only regime-consistent in a trend or expansion in the same direction.
        expected = "trend_up" if long_ok else "trend_down"
        regime_ok = regime.structure in (expected, "expansion")
        evidence = [
            f"EMA20 {f.ema_fast:.5f} {'above' if long_ok else 'below'} EMA50 {f.ema_slow:.5f}.",
            f"Close {f.close:.5f} on the trend side of EMA20; ROC10 {f.roc:+.2f}%.",
            f"ADX {f.adx:.1f}, +DI {f.plus_di:.1f} / -DI {f.minus_di:.1f}.",
        ]
        invalidation = Invalidation(
            priceLevel=round(f.ema_slow, 5),
            condition=f"Close {'below' if long_ok else 'above'} EMA50.",
        )
    else:
        direction, conviction, regime_ok = "NEUTRAL", 0.0, True
        evidence = [
            f"EMAs, close and ROC10 ({f.roc:+.2f}%) are not aligned; ADX {f.adx:.1f}.",
        ]
        invalidation = Invalidation(condition="EMA20/EMA50, close and ROC align in one direction.")

    return Signal(
        agentId=MODULE_ID,
        cycleId=cycle_id,
        symbol=symbol,
        ts=ts,
        direction=direction,
        conviction=round(conviction, 4),
        horizon="15m–2h",
        regimeOk=regime_ok,
        evidence=evidence,
        invalidation=invalidation,
        dataQuality=ctx.data_quality,
        moduleVersion=MODULE_VERSION,
    )
