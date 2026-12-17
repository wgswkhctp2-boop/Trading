"""Stage 7: the critic is off by default, runs only on candidates, can only lower or veto."""

from types import SimpleNamespace

import pytest

from app.decision.engine import ENTRY_THRESHOLD
from app.decision.llm_critic import ClaudeCritic, CriticOutput, apply_review
from app.domain.schemas import Decision
from app.services.pipeline import build_critic, build_demo_pipeline


def _decision(confidence=0.6, action="ENTER_LONG"):
    return Decision(
        cycleId="c1",
        symbol="SPX",
        action=action,
        confidence=confidence,
        citedSignals=["trend-hunter"],
        rationale="r.",
        requiresCritic=action != "HOLD",
    )


class FakeMessages:
    def __init__(self, output=None, error=None, stop_reason="end_turn"):
        self.output, self.error, self.stop_reason = output, error, stop_reason
        self.calls = 0

    def parse(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(
            parsed_output=self.output,
            stop_reason=self.stop_reason,
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
        )


def critic_with(**kwargs):
    messages = FakeMessages(**kwargs)
    return ClaudeCritic("claude-haiku-5-5", client=SimpleNamespace(messages=messages)), messages


def test_disabled_by_default():
    assert build_critic() is None


def test_cannot_raise_confidence(demo_candles):
    from app.analytics import compute

    report = compute(demo_candles, "SPX", "c1")
    critic, _ = critic_with(output=CriticOutput(verdict="LOWER", confidence=0.99, note="n"))
    review = critic.review(_decision(0.6), report)
    assert review.confidenceAfter == 0.6
    critic, _ = critic_with(output=CriticOutput(verdict="PASS", confidence=1.0, note="n"))
    assert critic.review(_decision(0.6), report).confidenceAfter == 0.6
    assert apply_review(_decision(0.6), review, ENTRY_THRESHOLD).confidence == 0.6


def test_lower_and_veto(demo_candles):
    from app.analytics import compute

    report = compute(demo_candles, "SPX", "c1")
    critic, _ = critic_with(output=CriticOutput(verdict="LOWER", confidence=0.4, note="weak"))
    review = critic.review(_decision(0.6), report)
    after = apply_review(_decision(0.6), review, ENTRY_THRESHOLD)
    assert after.action == "ENTER_LONG" and after.confidence == 0.4

    critic, _ = critic_with(output=CriticOutput(verdict="LOWER", confidence=0.1, note="weak"))
    review = critic.review(_decision(0.6), report)
    assert apply_review(_decision(0.6), review, ENTRY_THRESHOLD).action == "HOLD"

    critic, _ = critic_with(output=CriticOutput(verdict="VETO", confidence=0.9, note="no"))
    review = critic.review(_decision(0.6), report)
    assert review.verdict == "VETO"
    assert apply_review(_decision(0.6), review, ENTRY_THRESHOLD).action == "HOLD"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"error": RuntimeError("network down")},
        {"output": None, "stop_reason": "refusal"},
        {"output": None},
    ],
)
def test_failures_veto(kwargs, demo_candles):
    from app.analytics import compute

    critic, _ = critic_with(**kwargs)
    review = critic.review(_decision(), compute(demo_candles, "SPX", "c1"))
    assert review.verdict == "VETO" and review.confidenceAfter == 0


def test_never_called_on_hold():
    critic, _ = critic_with(output=CriticOutput(verdict="PASS", confidence=1, note="n"))
    with pytest.raises(ValueError):
        critic.review(_decision(0.0, "HOLD"), None)


def test_pipeline_calls_critic_only_for_candidates():
    critic, messages = critic_with(output=CriticOutput(verdict="VETO", confidence=0, note="no"))
    pipeline = build_demo_pipeline(critic=critic)
    holds = entries = 0
    for symbol in ("SPX", "SPY", "EURUSD", "BTCUSD", "ETH-USD", "NVDA", "AAPL", "QQQ"):
        no_critic = build_demo_pipeline(critic=None).run(symbol)
        run = pipeline.run(symbol)
        if no_critic.decision.action == "HOLD":
            holds += 1
            assert run.critic is None
        else:
            entries += 1
            assert run.critic is not None and run.critic.verdict == "VETO"
            assert run.decision.action == "HOLD" and not run.verdict.approved
            assert run.execution is None
    assert messages.calls == entries
    assert holds and entries, "demo data should exercise both paths"
    assert critic.calls == entries and critic.input_tokens == 1000 * entries
