"""Stage 1: the v2 contract validates and rejects out-of-range values."""

import pytest
from pydantic import ValidationError

from app.domain.schemas import Decision, Invalidation, Signal, Verdict, VolatilityState
from tests.conftest import T0


def _signal(**overrides):
    data = dict(
        agentId="trend-hunter",
        cycleId="c1",
        symbol="SPX",
        ts=T0,
        direction="LONG",
        conviction=0.5,
        horizon="15m–2h",
        regimeOk=True,
        evidence=["x"],
        invalidation=Invalidation(priceLevel=1.0, condition="c"),
        dataQuality="OK",
        moduleVersion="t/1",
    )
    data.update(overrides)
    return Signal(**data)


def test_signal_valid_and_labelled_simulated():
    assert _signal().dataLabel == "SIMULATED"


@pytest.mark.parametrize(
    "overrides",
    [
        {"conviction": 1.2},
        {"conviction": -0.1},
        {"direction": "UP"},
        {"evidence": []},
        {"evidence": ["a"] * 6},
        {"dataQuality": "FINE"},
        {"agentId": "master"},
    ],
)
def test_signal_rejects_invalid(overrides):
    with pytest.raises(ValidationError):
        _signal(**overrides)


def test_decision_has_no_size_field():
    assert "size" not in Decision.model_fields
    assert not any("size" in name.lower() for name in Decision.model_fields)


def test_verdict_size_capped_at_half_percent():
    with pytest.raises(ValidationError):
        Verdict(
            approved=True, finalSizePercent=0.6, finalRiskAmount=1, sizeMultiplier=1, reasons=[]
        )


def test_volatility_multiplier_bounds():
    with pytest.raises(ValidationError):
        VolatilityState(regime="normal", expansion=False, bandWidthPct=1, sizeMultiplier=0.1)
