"""Deterministic analytics layer (architecture v2, section 4.1). No LLM calls.

``compute`` turns an OHLC series into four Signals plus a RegimeMap and a VolatilityState.
If the series is too short or stale it fails closed: every signal is NEUTRAL with a non-OK
``dataQuality``, which the DecisionEngine always turns into HOLD.
"""

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime

from app.analytics import context, patterns, structure, trend, volatility
from app.analytics.features import MIN_BARS, compute_features
from app.analytics.patterns import PatternClaim
from app.domain.schemas import (
    AnalyticsReport,
    Invalidation,
    MarketCandle,
    RegimeMap,
    Signal,
    VolatilityState,
)

MODULES = (
    (trend.MODULE_ID, trend.MODULE_VERSION),
    (volatility.MODULE_ID, volatility.MODULE_VERSION),
    (patterns.MODULE_ID, patterns.MODULE_VERSION),
    (structure.MODULE_ID, structure.MODULE_VERSION),
)


def compute(
    candles: Sequence[MarketCandle],
    symbol: str,
    cycle_id: str,
    now: datetime | None = None,
    extra_pattern_claims: Iterable[PatternClaim] = (),
    calendar: context.MarketCalendar = "24x7",
) -> AnalyticsReport:
    ctx = context.assess(candles, now, calendar)
    ts = candles[-1].timestamp if candles else (now or datetime.min)
    if len(candles) < MIN_BARS or ctx.data_quality == "STALE":
        return _fail_closed(candles, symbol, cycle_id, ts, ctx)

    f = compute_features(candles)
    regime = structure.regime_map(f, ctx)
    vol = volatility.state(f)
    signals = [
        trend.signal(f, regime, ctx, symbol, cycle_id, ts),
        volatility.signal(f, vol, regime, ctx, symbol, cycle_id, ts),
        patterns.signal(candles, f, regime, ctx, symbol, cycle_id, ts, extra_pattern_claims),
        structure.signal(f, regime, ctx, symbol, cycle_id, ts),
    ]
    return AnalyticsReport(
        cycleId=cycle_id, symbol=symbol, ts=ts, signals=signals, regime=regime, volatility=vol
    )


class AnalyticsSignalSource:
    """SignalSource port implementation backed by the deterministic modules above.

    Real prices need ``clock`` so that old bars (feed down, market closed) count as STALE.
    """

    def __init__(
        self,
        calendar: context.MarketCalendar = "24x7",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.calendar = calendar
        self.clock = clock

    def compute(
        self, candles: Sequence[MarketCandle], symbol: str, cycle_id: str
    ) -> AnalyticsReport:
        now = self.clock() if self.clock else None
        return compute(candles, symbol, cycle_id, now=now, calendar=self.calendar)


def _fail_closed(
    candles: Sequence[MarketCandle],
    symbol: str,
    cycle_id: str,
    ts: datetime,
    ctx: context.MarketContext,
) -> AnalyticsReport:
    quality = ctx.data_quality if ctx.data_quality != "OK" else "DEGRADED"
    signals = [
        Signal(
            agentId=module_id,
            cycleId=cycle_id,
            symbol=symbol,
            ts=ts,
            direction="NEUTRAL",
            conviction=0.0,
            horizon="n/a",
            regimeOk=False,
            evidence=[f"Not computed: {ctx.quality_note}"],
            invalidation=Invalidation(condition="Complete, fresh data is available."),
            dataQuality=quality,
            moduleVersion=version,
        )
        for module_id, version in MODULES
    ]
    return AnalyticsReport(
        cycleId=cycle_id,
        symbol=symbol,
        ts=ts,
        signals=signals,
        regime=RegimeMap(structure="range", keyLevels=[], atrPct=0.0, session=ctx.session),
        volatility=VolatilityState(
            regime="normal", expansion=False, bandWidthPct=0.0, sizeMultiplier=1.0
        ),
    )
