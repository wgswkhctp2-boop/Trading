"""Pattern Hunter: candlestick patterns, each claim validated against the data by code.

Detection and validation are deliberately separate. ``detect`` proposes ``PatternClaim``s;
``validate_claims`` re-checks every claim against the candles it names, using strict
definitions, and drops (and logs) any claim the data does not support. Claims from any
other source (for example a future LLM reader) must go through the same validator.
"""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.analytics.context import MarketContext
from app.analytics.features import Features
from app.domain.schemas import Invalidation, MarketCandle, RegimeMap, Signal

logger = logging.getLogger(__name__)

MODULE_ID = "pattern-hunter"
MODULE_VERSION = "patterns/1.0.0"

PatternName = Literal["bullish_engulfing", "bearish_engulfing", "hammer", "shooting_star"]
PATTERN_DIRECTION: dict[str, Literal["LONG", "SHORT"]] = {
    "bullish_engulfing": "LONG",
    "hammer": "LONG",
    "bearish_engulfing": "SHORT",
    "shooting_star": "SHORT",
}
BASE_CONVICTION = {
    "bullish_engulfing": 0.6,
    "bearish_engulfing": 0.6,
    "hammer": 0.5,
    "shooting_star": 0.5,
}
# Only patterns in the newest bars count for the current cycle.
RECENT_BARS = 3
# Body must be at least this share of the ATR for an engulfing bar to count.
MIN_BODY_ATR = 0.3
# Pin bar: long wick at least this multiple of the body, opposite wick at most this share of range.
PIN_WICK_BODY = 2.0
PIN_OPPOSITE_WICK = 0.25


@dataclass(frozen=True)
class PatternClaim:
    name: str
    index: int  # index of the bar that completes the pattern
    source: str = "detector"


def _body(c: MarketCandle) -> float:
    return abs(c.close - c.open)


def _is_bullish_engulfing(prev: MarketCandle, cur: MarketCandle, atr: float) -> bool:
    return (
        prev.close < prev.open
        and cur.close > cur.open
        and cur.open <= prev.close
        and cur.close >= prev.open
        and _body(cur) > _body(prev)
        and _body(cur) >= MIN_BODY_ATR * atr
    )


def _is_bearish_engulfing(prev: MarketCandle, cur: MarketCandle, atr: float) -> bool:
    return (
        prev.close > prev.open
        and cur.close < cur.open
        and cur.open >= prev.close
        and cur.close <= prev.open
        and _body(cur) > _body(prev)
        and _body(cur) >= MIN_BODY_ATR * atr
    )


def _is_hammer(cur: MarketCandle, atr: float) -> bool:
    rng = cur.high - cur.low
    if rng <= 0:
        return False
    body = max(_body(cur), rng * 0.05)
    lower = min(cur.open, cur.close) - cur.low
    upper = cur.high - max(cur.open, cur.close)
    return lower >= PIN_WICK_BODY * body and upper <= PIN_OPPOSITE_WICK * rng and rng >= 0.5 * atr


def _is_shooting_star(cur: MarketCandle, atr: float) -> bool:
    rng = cur.high - cur.low
    if rng <= 0:
        return False
    body = max(_body(cur), rng * 0.05)
    upper = cur.high - max(cur.open, cur.close)
    lower = min(cur.open, cur.close) - cur.low
    return upper >= PIN_WICK_BODY * body and lower <= PIN_OPPOSITE_WICK * rng and rng >= 0.5 * atr


def _check(name: str, candles: Sequence[MarketCandle], index: int, atr: float) -> str | None:
    """Return None if the claim holds, else the reason it fails."""
    if name not in PATTERN_DIRECTION:
        return f"unknown pattern '{name}'"
    if not 0 <= index < len(candles):
        return f"bar index {index} is outside the series (0..{len(candles) - 1})"
    cur = candles[index]
    if name in ("bullish_engulfing", "bearish_engulfing"):
        if index == 0:
            return "engulfing needs a previous bar"
        prev = candles[index - 1]
        ok = (
            _is_bullish_engulfing(prev, cur, atr)
            if name == "bullish_engulfing"
            else _is_bearish_engulfing(prev, cur, atr)
        )
        return None if ok else "bar does not engulf the previous body in the claimed direction"
    ok = _is_hammer(cur, atr) if name == "hammer" else _is_shooting_star(cur, atr)
    return None if ok else "wick/body proportions do not match the pattern"


def detect(candles: Sequence[MarketCandle], atr: float) -> list[PatternClaim]:
    claims: list[PatternClaim] = []
    start = max(1, len(candles) - RECENT_BARS)
    for i in range(start, len(candles)):
        prev, cur = candles[i - 1], candles[i]
        if _is_bullish_engulfing(prev, cur, atr):
            claims.append(PatternClaim("bullish_engulfing", i))
        if _is_bearish_engulfing(prev, cur, atr):
            claims.append(PatternClaim("bearish_engulfing", i))
        if _is_hammer(cur, atr):
            claims.append(PatternClaim("hammer", i))
        if _is_shooting_star(cur, atr):
            claims.append(PatternClaim("shooting_star", i))
    return claims


def validate_claims(
    claims: Iterable[PatternClaim], candles: Sequence[MarketCandle], atr: float
) -> list[PatternClaim]:
    """Keep only claims the data supports; log every rejection."""
    valid: list[PatternClaim] = []
    for claim in claims:
        reason = _check(claim.name, candles, claim.index, atr)
        if reason is None:
            valid.append(claim)
        else:
            logger.warning(
                "Rejected pattern claim %s at bar %d from %s: %s",
                claim.name,
                claim.index,
                claim.source,
                reason,
            )
    return valid


def signal(
    candles: Sequence[MarketCandle],
    f: Features,
    regime: RegimeMap,
    ctx: MarketContext,
    symbol: str,
    cycle_id: str,
    ts: datetime,
    extra_claims: Iterable[PatternClaim] = (),
) -> Signal:
    claims = validate_claims([*detect(candles, f.atr), *extra_claims], candles, f.atr)
    recent = [c for c in claims if c.index >= len(candles) - RECENT_BARS]
    long_score = sum(BASE_CONVICTION[c.name] for c in recent if PATTERN_DIRECTION[c.name] == "LONG")
    short_score = sum(
        BASE_CONVICTION[c.name] for c in recent if PATTERN_DIRECTION[c.name] == "SHORT"
    )
    names = sorted({c.name for c in recent})

    if long_score > short_score:
        direction = "LONG"
    elif short_score > long_score:
        direction = "SHORT"
    else:
        direction = "NEUTRAL"

    if direction == "NEUTRAL":
        conviction = 0.0
        evidence = (
            [f"Conflicting patterns: {', '.join(names)}."]
            if names
            else ["No validated candlestick pattern in the last 3 bars."]
        )
        invalidation = Invalidation(condition="A validated pattern appears.")
        regime_ok = True
    else:
        net = abs(long_score - short_score)
        # Reversal patterns at a key level carry more weight than in the middle of a range.
        near_level = any(abs(f.close - lvl) <= f.atr for lvl in regime.keyLevels)
        conviction = min(1.0, net + (0.2 if near_level else 0.0))
        trigger = max(recent, key=lambda c: c.index)
        bar = candles[trigger.index]
        evidence = [
            f"Validated {', '.join(names)} within the last {RECENT_BARS} bars.",
            f"{'Near' if near_level else 'Not near'} a key level (ATR {f.atr:.5f}).",
        ]
        level = bar.low if direction == "LONG" else bar.high
        invalidation = Invalidation(
            priceLevel=round(level, 5),
            condition=f"Close {'below the low' if direction == 'LONG' else 'above the high'} "
            "of the pattern bar.",
        )
        # A reversal against a strong trend is not regime-consistent.
        against = (direction == "LONG" and regime.structure == "trend_down") or (
            direction == "SHORT" and regime.structure == "trend_up"
        )
        regime_ok = not against

    return Signal(
        agentId=MODULE_ID,
        cycleId=cycle_id,
        symbol=symbol,
        ts=ts,
        direction=direction,
        conviction=round(conviction, 4),
        horizon="15m–1h",
        regimeOk=regime_ok,
        evidence=evidence,
        invalidation=invalidation,
        dataQuality=ctx.data_quality,
        moduleVersion=MODULE_VERSION,
        patternsDetected=names,
    )
