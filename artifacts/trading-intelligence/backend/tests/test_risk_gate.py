"""Stage 5: hard 0.5% / 2% limits, downsizing, veto without the engine."""

import pytest

from app.decision.risk_gate import HARD_DAILY_LOSS_PCT, HardRiskGate, size_multiplier_for
from app.domain.schemas import AccountState, Decision, RiskSettings, VolatilityState

gate = HardRiskGate()


def decision(action="ENTER_LONG", confidence=0.6):
    # Built by hand: the gate does not depend on the engine ("veto works without Master").
    return Decision(
        cycleId="c1",
        symbol="SPX",
        action=action,
        confidence=confidence,
        citedSignals=["trend-hunter"],
        rationale="r",
        requiresCritic=action != "HOLD",
    )


def vol(regime="normal"):
    return VolatilityState(
        regime=regime, expansion=False, bandWidthPct=1.0, sizeMultiplier=size_multiplier_for(regime)
    )


def acct(day_pnl=0.0, open_risk=0.0, positions=0, drawdown=0.0):
    return AccountState(
        currency="USD",
        equity=100_000.0,
        dayPnlPercent=day_pnl,
        openRiskPercent=open_risk,
        openPositions=positions,
        drawdownPercent=drawdown,
    )


def test_normal_entry_gets_half_percent(risk_settings):
    v = gate.check(decision(), vol(), acct(), risk_settings)
    assert v.approved and v.finalSizePercent == 0.5 and v.finalRiskAmount == 500.0


def test_per_trade_limit_cannot_be_loosened_by_settings():
    loose = RiskSettings(
        riskPerTradePercent=5, dailyLossLimitPercent=20, maxDrawdownPercent=50, maxOpenPositions=20
    )
    v = gate.check(decision(), vol(), acct(), loose)
    assert v.approved and v.finalSizePercent == 0.5


def test_settings_can_tighten(risk_settings):
    tight = risk_settings.model_copy(update={"riskPerTradePercent": 0.2})
    assert gate.check(decision(), vol(), acct(), tight).finalSizePercent == 0.2


@pytest.mark.parametrize(
    "regime,expected", [("low", 0.5), ("normal", 0.5), ("high", 0.25), ("extreme", 0.125)]
)
def test_volatility_downsizing(regime, expected, risk_settings):
    v = gate.check(decision(), vol(regime), acct(), risk_settings)
    assert v.approved and v.finalSizePercent == expected


def test_gate_ignores_tampered_multiplier(risk_settings):
    tampered = VolatilityState(regime="extreme", expansion=True, bandWidthPct=5, sizeMultiplier=1.0)
    assert gate.check(decision(), tampered, acct(), risk_settings).finalSizePercent == 0.125


def test_daily_limit_vetoes_when_exhausted(risk_settings):
    v = gate.check(decision(), vol(), acct(day_pnl=-1.5, open_risk=0.5), risk_settings)
    assert not v.approved and "Daily loss limit" in v.vetoReason and v.finalSizePercent == 0


@pytest.mark.parametrize(
    "day_pnl,open_risk", [(-1.8, 0.0), (-1.0, 0.85), (0.0, 1.7), (-1.9, 0.0), (-0.3, 1.4)]
)
def test_downsizing_never_exceeds_daily_limit(day_pnl, open_risk, risk_settings):
    v = gate.check(decision(), vol(), acct(day_pnl=day_pnl, open_risk=open_risk), risk_settings)
    used = max(0.0, -day_pnl) + open_risk
    if v.approved:
        assert used + v.finalSizePercent <= HARD_DAILY_LOSS_PCT + 1e-12
        assert v.finalSizePercent <= 0.5
    else:
        assert v.finalSizePercent == 0


def test_tiny_remainder_is_vetoed(risk_settings):
    v = gate.check(decision(), vol(), acct(day_pnl=-1.98), risk_settings)
    assert not v.approved and "minimum" in v.vetoReason


def test_hold_is_never_approved(risk_settings):
    v = gate.check(decision("HOLD", 0.0), vol(), acct(), risk_settings)
    assert not v.approved and v.vetoReason


def test_drawdown_limit_vetoes(risk_settings):
    # risk_settings.maxDrawdownPercent is 8.0.
    at_limit = gate.check(decision(), vol(), acct(drawdown=8.0), risk_settings)
    assert not at_limit.approved and "Drawdown" in at_limit.vetoReason
    past_limit = gate.check(decision(), vol(), acct(drawdown=12.5), risk_settings)
    assert not past_limit.approved and past_limit.finalSizePercent == 0


def test_below_drawdown_limit_still_trades(risk_settings):
    v = gate.check(decision(), vol(), acct(drawdown=7.99), risk_settings)
    assert v.approved and v.finalSizePercent == 0.5


def test_tighter_drawdown_setting_applies(risk_settings):
    tight = risk_settings.model_copy(update={"maxDrawdownPercent": 5.0})
    assert not gate.check(decision(), vol(), acct(drawdown=5.0), tight).approved
    assert gate.check(decision(), vol(), acct(drawdown=5.0), risk_settings).approved


def test_max_open_positions(risk_settings):
    v = gate.check(decision(), vol(), acct(positions=4), risk_settings)
    assert not v.approved and "positions open" in v.vetoReason


def test_gate_vetoes_high_confidence_too(risk_settings):
    v = gate.check(decision(confidence=1.0), vol(), acct(day_pnl=-2.5), risk_settings)
    assert not v.approved


def test_higher_caps_are_explicit_and_settings_cannot_raise_any_cap():
    loose = RiskSettings(
        riskPerTradePercent=5, dailyLossLimitPercent=20, maxDrawdownPercent=50, maxOpenPositions=20
    )
    assert gate.check(decision(), vol(), acct(), loose).finalSizePercent == 0.5
    higher = HardRiskGate(risk_cap=2, daily_cap=4)
    assert higher.check(decision(), vol(), acct(), loose).finalSizePercent == 2
    assert higher.check(decision(), vol(), acct(day_pnl=-3), loose).finalSizePercent == 1
    assert not higher.check(decision(), vol(), acct(day_pnl=-4), loose).approved
