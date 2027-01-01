"""Volatility Analyst: volatility regime + band-breakout signal (code, not LLM)."""

from datetime import datetime

from app.analytics.context import MarketContext
from app.analytics.features import Features
from app.decision.risk_gate import size_multiplier_for
from app.domain.schemas import Invalidation, RegimeMap, Signal, VolatilityRegime, VolatilityState

MODULE_ID = "volatility-analyst"
MODULE_VERSION = "volatility/1.0.0"

# Percentile rank of realised volatility over the lookback window.
RANK_LOW = 20.0
RANK_HIGH = 80.0
RANK_EXTREME = 95.0
# Band width above this multiple of its 20-bar average counts as expansion.
EXPANSION_RATIO = 1.2


def classify(f: Features) -> VolatilityRegime:
    if f.realized_vol_rank >= RANK_EXTREME:
        return "extreme"
    if f.realized_vol_rank >= RANK_HIGH:
        return "high"
    if f.realized_vol_rank <= RANK_LOW:
        return "low"
    return "normal"


def state(f: Features) -> VolatilityState:
    regime = classify(f)
    return VolatilityState(
        regime=regime,
        expansion=f.band_width_avg > 0 and f.band_width_pct > f.band_width_avg * EXPANSION_RATIO,
        bandWidthPct=round(f.band_width_pct, 4),
        sizeMultiplier=size_multiplier_for(regime),
    )


def signal(
    f: Features,
    vol: VolatilityState,
    regime: RegimeMap,
    ctx: MarketContext,
    symbol: str,
    cycle_id: str,
    ts: datetime,
) -> Signal:
    """Directional only on an expanding band with a close outside it (a breakout)."""
    above = f.close > f.band_upper
    below = f.close < f.band_lower
    ratio = f.band_width_pct / f.band_width_avg if f.band_width_avg else 1.0
    if vol.expansion and (above or below):
        direction = "LONG" if above else "SHORT"
        conviction = max(0.0, min(1.0, (ratio - 1.0) * 1.5 + 0.2))
        evidence = [
            f"Band width {f.band_width_pct:.3f}% is {ratio:.2f}x its 20-bar average.",
            f"Close {f.close:.5f} is {'above the upper' if above else 'below the lower'} band.",
            f"Volatility regime {vol.regime} (rank {f.realized_vol_rank:.0f}).",
        ]
        invalidation = Invalidation(
            priceLevel=round(f.band_mid, 5),
            condition="Close back inside the band mid-line.",
        )
    else:
        direction, conviction = "NEUTRAL", 0.0
        evidence = [
            f"No band breakout (width {ratio:.2f}x average, regime {vol.regime}).",
        ]
        invalidation = Invalidation(condition="Expanding band with a close outside it.")
    return Signal(
        agentId=MODULE_ID,
        cycleId=cycle_id,
        symbol=symbol,
        ts=ts,
        direction=direction,
        conviction=round(conviction, 4),
        horizon="15m–1h",
        # Extreme volatility is not a regime this module trusts its own breakouts in.
        regimeOk=vol.regime != "extreme",
        evidence=evidence,
        invalidation=invalidation,
        dataQuality=ctx.data_quality,
        moduleVersion=MODULE_VERSION,
    )
