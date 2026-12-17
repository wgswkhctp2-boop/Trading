"""Market Analyst: classify market structure into a RegimeMap (code, not LLM)."""

from datetime import datetime

from app.analytics.context import MarketContext
from app.analytics.features import Features
from app.domain.schemas import Invalidation, RegimeMap, RegimeStructure, Signal

MODULE_ID = "market-analyst"
MODULE_VERSION = "structure/1.0.0"

ADX_TRENDING = 25.0
WIDTH_RANK_EXPANSION = 80.0
WIDTH_RANK_CONTRACTION = 20.0


def classify(f: Features) -> RegimeStructure:
    slope = f.ema_slow - f.ema_slow_prev
    if f.adx >= ADX_TRENDING and f.ema_fast > f.ema_slow and slope > 0:
        return "trend_up"
    if f.adx >= ADX_TRENDING and f.ema_fast < f.ema_slow and slope < 0:
        return "trend_down"
    if f.band_width_rank >= WIDTH_RANK_EXPANSION:
        return "expansion"
    if f.band_width_rank <= WIDTH_RANK_CONTRACTION:
        return "contraction"
    return "range"


def regime_map(f: Features, ctx: MarketContext) -> RegimeMap:
    levels = sorted({f.swing_low, f.prior_swing_low, f.swing_high, f.prior_swing_high})
    return RegimeMap(
        structure=classify(f),
        keyLevels=[round(level, 5) for level in levels],
        atrPct=round(f.atr_pct, 4),
        session=ctx.session,
    )


def signal(
    f: Features, regime: RegimeMap, ctx: MarketContext, symbol: str, cycle_id: str, ts: datetime
) -> Signal:
    """Context-only signal: leans with an established trend, neutral otherwise."""
    if regime.structure in ("trend_up", "trend_down"):
        direction = "LONG" if regime.structure == "trend_up" else "SHORT"
        conviction = min(1.0, (f.adx - ADX_TRENDING) / 25 + 0.4)
        level = f.swing_low if direction == "LONG" else f.swing_high
        evidence = [
            f"Structure is {regime.structure} (ADX {f.adx:.1f}, EMA20 vs EMA50 aligned).",
            f"Slow EMA moved {f.ema_slow - f.ema_slow_prev:+.5f} over the last 5 bars.",
        ]
        invalidation = Invalidation(
            priceLevel=round(level, 5),
            condition=f"Close {'below' if direction == 'LONG' else 'above'} the 20-bar swing.",
        )
    else:
        direction, conviction = "NEUTRAL", 0.0
        evidence = [f"Structure is {regime.structure} (ADX {f.adx:.1f}); no directional lean."]
        invalidation = Invalidation(condition="Structure turns into a trend.")
    return Signal(
        agentId=MODULE_ID,
        cycleId=cycle_id,
        symbol=symbol,
        ts=ts,
        direction=direction,
        conviction=round(conviction, 4),
        horizon="15m–4h",
        regimeOk=True,
        evidence=evidence,
        invalidation=invalidation,
        dataQuality=ctx.data_quality,
        moduleVersion=MODULE_VERSION,
    )
