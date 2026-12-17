"""Stage 4: the rule engine is deterministic and fails closed."""

from app.analytics import compute
from app.decision.engine import RuleDecisionEngine
from app.domain.schemas import Invalidation, RegimeMap, RiskSettings, Signal, VolatilityState
from app.research.backtest import run_backtest
from app.services.demo_trading import demo_trading_service
from tests.conftest import T0

REGIME = RegimeMap(structure="trend_up", keyLevels=[], atrPct=0.2, session="new_york")
VOL = VolatilityState(regime="normal", expansion=False, bandWidthPct=1.0, sizeMultiplier=1.0)


def sig(agent, direction, conviction, regime_ok=True, quality="OK"):
    return Signal(
        agentId=agent,
        cycleId="c1",
        symbol="SPX",
        ts=T0,
        direction=direction,
        conviction=conviction,
        horizon="h",
        regimeOk=regime_ok,
        evidence=["e"],
        invalidation=Invalidation(condition="c"),
        dataQuality=quality,
        moduleVersion="v",
    )


engine = RuleDecisionEngine()


def test_blackout_when_no_directional_signal(account):
    signals = [sig(a, "NEUTRAL", 0) for a in ("trend-hunter", "pattern-hunter")]
    d = engine.decide(signals, REGIME, VOL, account)
    assert d.action == "HOLD" and "Blackout" in d.rationale and not d.requiresCritic


def test_no_signals_is_hold(account):
    assert engine.decide([], REGIME, VOL, account).action == "HOLD"


def test_bad_data_quality_forces_hold(account):
    signals = [
        sig("trend-hunter", "LONG", 1.0),
        sig("pattern-hunter", "LONG", 1.0, quality="DEGRADED"),
    ]
    assert engine.decide(signals, REGIME, VOL, account).action == "HOLD"


def test_regime_inconsistent_signal_is_ignored(account):
    signals = [sig("trend-hunter", "LONG", 1.0, regime_ok=False)]
    assert engine.decide(signals, REGIME, VOL, account).action == "HOLD"


def test_context_alone_never_enters(account):
    signals = [sig("market-analyst", "LONG", 1.0), sig("trend-hunter", "NEUTRAL", 0)]
    d = engine.decide(signals, REGIME, VOL, account)
    assert d.action == "HOLD" and "context" in d.rationale


def test_conflict_is_hold(account):
    signals = [sig("trend-hunter", "LONG", 0.8), sig("pattern-hunter", "SHORT", 0.8)]
    d = engine.decide(signals, REGIME, VOL, account)
    assert d.action == "HOLD" and "Conflicting" in d.rationale


def test_weighted_entry(account):
    signals = [
        sig("trend-hunter", "LONG", 0.8),
        sig("market-analyst", "LONG", 0.5),
        sig("volatility-analyst", "NEUTRAL", 0),
        sig("pattern-hunter", "NEUTRAL", 0),
    ]
    d = engine.decide(signals, REGIME, VOL, account)
    assert d.action == "ENTER_LONG"
    assert abs(d.confidence - (0.35 * 0.8 + 0.10 * 0.5)) < 1e-9
    assert d.citedSignals == ["trend-hunter", "market-analyst"] and d.requiresCritic


def test_below_threshold_is_hold(account):
    d = engine.decide([sig("trend-hunter", "SHORT", 0.5)], REGIME, VOL, account)
    assert d.action == "HOLD" and "threshold" in d.rationale


def test_engine_is_deterministic(demo_candles, account):
    report = compute(demo_candles, "SPX", "c1")
    a = engine.decide(report.signals, report.regime, report.volatility, account)
    b = engine.decide(report.signals, report.regime, report.volatility, account)
    assert a == b


def test_backtest_decision_log_is_reproducible():
    candles = demo_trading_service.get_candles("NVDA", 600)
    first = run_backtest(candles, "NVDA")
    second = run_backtest(candles, "NVDA")
    assert first.decision_log_sha256 == second.decision_log_sha256
    assert first.cycles == first.holds + first.entries_proposed
    assert first.trades + first.vetoed_by_gate == first.entries_proposed
    assert all(0 < t.risk_pct <= 0.5 for t in first.trade_list)


def test_backtest_enforces_max_drawdown_limit():
    candles = demo_trading_service.get_candles("NVDA", 1500)
    loose = RiskSettings(
        riskPerTradePercent=0.5,
        dailyLossLimitPercent=2.0,
        maxDrawdownPercent=50.0,
        maxOpenPositions=4,
    )
    tight = loose.model_copy(update={"maxDrawdownPercent": 1.0})
    baseline = run_backtest(candles, "NVDA", risk_settings=loose)
    capped = run_backtest(candles, "NVDA", risk_settings=tight)
    # The baseline must actually breach the tight limit, or the test proves nothing.
    assert baseline.max_drawdown_pct > 1.0
    # With the cap, drawdown stays near the limit (at most one more trade's loss past it),
    # the circuit breaker opens trades fewer, and gate vetoes rise.
    assert capped.max_drawdown_pct <= 1.0 + 0.75
    assert capped.max_drawdown_pct < baseline.max_drawdown_pct
    assert capped.trades < baseline.trades
    assert capped.vetoed_by_gate > baseline.vetoed_by_gate
