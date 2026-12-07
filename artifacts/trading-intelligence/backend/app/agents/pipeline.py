"""Deterministic multi-agent analysis pipeline.

Four specialist agents read the same candle series and indicator set, the risk
manager gates the result against guardrails, the critic checks for disagreement,
and the master agent weights every vote into a single research signal. Nothing
here calls a model or a broker: it is arithmetic over generated demo candles,
which keeps the demo honest and reproducible.
"""

import math
from dataclasses import dataclass

from app.agents.verdicts import Verdict
from app.domain.schemas import MarketSnapshot, RiskSettings
from app.services.indicators import IndicatorSet

DIRECTION_THRESHOLD = 0.12
EXPOSURE_CEILING = 0.8


@dataclass(frozen=True)
class PipelineResult:
    verdicts: list[Verdict]
    bias: float
    confidence: float
    direction: str
    summary: str


class AnalysisPipeline:
    # Specialist weights: trend and structure dominate, patterns confirm,
    # volatility mostly dampens rather than steers.
    WEIGHTS = {
        "market-analyst": 1.0,
        "trend-hunter": 1.3,
        "pattern-hunter": 0.8,
        "volatility-analyst": 0.6,
    }

    def run(
        self,
        snapshot: MarketSnapshot,
        indicators: IndicatorSet,
        risk: RiskSettings,
        *,
        open_positions: int = 0,
        risk_used_percent: float = 0.0,
        day_pnl_percent: float = 0.0,
    ) -> PipelineResult:
        specialists = [
            self._market_structure(indicators),
            self._trend(indicators),
            self._pattern(snapshot),
            self._volatility(indicators),
        ]
        bias, confidence, dispersion = self._aggregate(specialists)
        risk_verdict = self._risk_gate(
            bias, risk, open_positions, risk_used_percent, day_pnl_percent
        )
        bias *= risk_verdict.influence
        # A gate that blocks or damps exposure should also lower stated conviction,
        # not just shrink the directional vote.
        confidence *= 0.6 + 0.4 * risk_verdict.influence
        critic_verdict = self._critic(specialists, bias, dispersion)
        confidence = max(5.0, min(95.0, confidence * critic_verdict.influence))

        direction = self._direction(bias)
        master_verdict = Verdict(
            agent_id="master",
            agent_name="Master Agent",
            bias=bias,
            confidence=confidence,
            rationale=(
                f"{snapshot.symbol} composite bias {bias:+.2f} across {len(specialists)} "
                f"specialists; spread {dispersion:.2f}; risk gate "
                f"{self._gate_word(risk_verdict)}."
            ),
            sentiment="SUPPORT" if direction == "LONG_BIAS" else (
                "CAUTION" if direction == "SHORT_BIAS" else "NEUTRAL"
            ),
        )
        return PipelineResult(
            verdicts=[*specialists, risk_verdict, critic_verdict, master_verdict],
            bias=bias,
            confidence=confidence,
            direction=direction,
            summary=master_verdict.rationale,
        )

    # ------------------------------------------------------------------ agents

    def _market_structure(self, ind: IndicatorSet) -> Verdict:
        stretch = (ind.close - ind.ema50) / ind.atr14
        bias = math.tanh(stretch / 3)
        confidence = 55 + min(25.0, abs(stretch) * 8)
        side = "above" if stretch >= 0 else "below"
        return Verdict(
            agent_id="market-analyst",
            agent_name="Market Analyst",
            bias=bias,
            confidence=confidence,
            rationale=(
                f"Close {ind.close:,.2f} trades {abs(stretch):.1f} ATR {side} EMA 50 "
                f"({ind.ema50:,.2f}); structure reads {self._label(bias)}."
            ),
            sentiment=self._sentiment(bias, confidence),
        )

    def _trend(self, ind: IndicatorSet) -> Verdict:
        gap = (ind.ema20 - ind.ema50) / ind.atr14
        bias = math.tanh(gap / 2)
        # RSI extremes damp rather than reverse the trend vote.
        stretch = max(0.0, (ind.rsi14 - 70) / 30, (30 - ind.rsi14) / 30)
        bias *= 1 - 0.5 * min(1.0, stretch)
        confidence = 60 + min(25.0, abs(gap) * 10)
        return Verdict(
            agent_id="trend-hunter",
            agent_name="Trend Hunter",
            bias=bias,
            confidence=confidence,
            rationale=(
                f"EMA 20 ({ind.ema20:,.2f}) sits {gap:+.2f} ATR against EMA 50, "
                f"RSI 14 at {ind.rsi14:.1f}; momentum votes {self._label(bias)}."
            ),
            sentiment=self._sentiment(bias, confidence),
        )

    def _pattern(self, snapshot: MarketSnapshot) -> Verdict:
        recent = snapshot.candles[-10:]
        higher_highs = sum(1 for prev, cur in zip(recent, recent[1:]) if cur.high > prev.high)
        higher_lows = sum(1 for prev, cur in zip(recent, recent[1:]) if cur.low > prev.low)
        lower_highs = sum(1 for prev, cur in zip(recent, recent[1:]) if cur.high < prev.high)
        lower_lows = sum(1 for prev, cur in zip(recent, recent[1:]) if cur.low < prev.low)
        score = (higher_highs + higher_lows) - (lower_highs + lower_lows)
        total = max(1, 2 * (len(recent) - 1))
        bias = max(-1.0, min(1.0, score / total))
        confidence = 55 + abs(bias) * 25
        return Verdict(
            agent_id="pattern-hunter",
            agent_name="Pattern Hunter",
            bias=bias,
            confidence=confidence,
            rationale=(
                f"Last 10 candles show {higher_highs} higher highs and {higher_lows} higher "
                f"lows versus {lower_highs}/{lower_lows} lower; pattern score "
                f"{score:+d}/{total}."
            ),
            sentiment=self._sentiment(bias, confidence),
        )

    def _volatility(self, ind: IndicatorSet) -> Verdict:
        expanding = ind.volume_ratio > 1.15
        contracting = ind.volume_ratio < 0.85
        confidence = 55.0
        if expanding:
            confidence = 70.0
        elif contracting:
            confidence = 50.0
        note = "expanding" if expanding else "contracting" if contracting else "stable"
        return Verdict(
            agent_id="volatility-analyst",
            agent_name="Volatility Analyst",
            bias=0.0,  # volatility regime is not directional; it dampens the vote
            confidence=confidence,
            rationale=(
                f"ATR 14 is {ind.atr_percent:.2f}% of price and short-term range is "
                f"{note} ({ind.volume_ratio:.2f}x baseline); no directional claim."
            ),
            sentiment="CAUTION" if expanding else "NEUTRAL",
        )

    def _risk_gate(
        self,
        bias: float,
        risk: RiskSettings,
        open_positions: int,
        risk_used_percent: float,
        day_pnl_percent: float,
    ) -> Verdict:
        capacity = risk.maxOpenPositions
        utilization = risk_used_percent / 100
        if open_positions >= capacity:
            return Verdict(
                agent_id="risk-manager",
                agent_name="Risk Manager",
                bias=0.0,
                confidence=40.0,
                influence=0.25,
                rationale=(
                    f"Position capacity reached ({open_positions}/{capacity}); new exposure "
                    "is blocked, so directional conviction is cut to a quarter."
                ),
                sentiment="CAUTION",
            )
        if day_pnl_percent <= -risk.dailyLossLimitPercent:
            return Verdict(
                agent_id="risk-manager",
                agent_name="Risk Manager",
                bias=0.0,
                confidence=35.0,
                influence=0.2,
                rationale=(
                    f"Daily loss {day_pnl_percent:+.2f}% breached the "
                    f"{risk.dailyLossLimitPercent:.1f}% guardrail; analysis is advisory only."
                ),
                sentiment="CAUTION",
            )
        if utilization >= EXPOSURE_CEILING:
            return Verdict(
                agent_id="risk-manager",
                agent_name="Risk Manager",
                bias=0.0,
                confidence=50.0,
                influence=0.5,
                rationale=(
                    f"Exposure is {risk_used_percent:.1f}% of equity, above the "
                    f"{EXPOSURE_CEILING * 100:.0f}% research ceiling; signals are damped."
                ),
                sentiment="CAUTION",
            )
        return Verdict(
            agent_id="risk-manager",
            agent_name="Risk Manager",
            bias=0.0,
            confidence=90.0,
            rationale=(
                f"Exposure {risk_used_percent:.1f}% of equity and {open_positions}/{capacity} "
                f"positions used; limits allow a {risk.riskPerTradePercent:.1f}% risk unit."
            ),
            sentiment="SUPPORT",
        )

    def _critic(self, specialists: list[Verdict], bias: float, dispersion: float) -> Verdict:
        weakest = min(specialists, key=lambda v: v.confidence)
        if dispersion >= 0.45:
            return Verdict(
                agent_id="critic",
                agent_name="Critic Agent",
                bias=0.0,
                confidence=45.0,
                influence=0.85,
                rationale=(
                    f"Specialists disagree (spread {dispersion:.2f}); treating the "
                    f"{bias:+.2f} composite as low-conviction and cutting confidence by 15%."
                ),
                sentiment="CAUTION",
            )
        return Verdict(
            agent_id="critic",
            agent_name="Critic Agent",
            bias=0.0,
            confidence=70.0,
            rationale=(
                f"Specialist spread is {dispersion:.2f}, inside the 0.45 tolerance; "
                f"weakest read is {weakest.confidence:.0f}% from {weakest.agent_name}."
            ),
            sentiment="NEUTRAL",
        )

    # -------------------------------------------------------------- aggregation

    def _aggregate(self, verdicts: list[Verdict]) -> tuple[float, float, float]:
        weights = [self.WEIGHTS[v.agent_id] * v.confidence for v in verdicts]
        total = sum(weights) or 1.0
        bias = sum(w * v.bias for w, v in zip(weights, verdicts)) / total
        mean_bias = bias
        variance = sum(w * (v.bias - mean_bias) ** 2 for w, v in zip(weights, verdicts)) / total
        dispersion = math.sqrt(variance)
        confidence = sum(weights) / len(weights)
        confidence *= 1 - 0.4 * min(1.0, dispersion)
        return bias, confidence, dispersion

    @staticmethod
    def _direction(bias: float) -> str:
        if bias > DIRECTION_THRESHOLD:
            return "LONG_BIAS"
        if bias < -DIRECTION_THRESHOLD:
            return "SHORT_BIAS"
        return "NEUTRAL"

    @staticmethod
    def _gate_word(verdict: Verdict) -> str:
        if verdict.influence >= 1.0:
            return "passed"
        return "damped" if verdict.sentiment == "CAUTION" else "neutral"

    @staticmethod
    def _label(bias: float) -> str:
        if bias > 0.25:
            return "constructive"
        if bias > DIRECTION_THRESHOLD:
            return "mildly constructive"
        if bias < -0.25:
            return "defensive"
        if bias < -DIRECTION_THRESHOLD:
            return "mildly defensive"
        return "neutral"

    @staticmethod
    def _sentiment(bias: float, confidence: float) -> str:
        if abs(bias) > DIRECTION_THRESHOLD and confidence >= 60:
            return "SUPPORT"
        if abs(bias) > DIRECTION_THRESHOLD:
            return "CAUTION"
        return "NEUTRAL"


analysis_pipeline = AnalysisPipeline()
