"""DecisionEngine: a deterministic rule, not an LLM (architecture v2, section 4.2).

score  = sum over eligible signals of weight * conviction * (+1 LONG / -1 SHORT)
action = ENTER_LONG / ENTER_SHORT when |score| >= ENTRY_THRESHOLD, otherwise HOLD

Fail-closed rules, checked first:
- any signal with dataQuality != OK          -> HOLD
- no eligible directional signal (blackout)  -> HOLD
- only the context module (Market Analyst)   -> HOLD
- opposing weight >= CONFLICT_RATIO * support -> HOLD (conflict)

The output carries direction and confidence only; RiskGate creates the size.
"""

from collections.abc import Sequence

from app.domain.schemas import AccountState, Decision, RegimeMap, Signal, VolatilityState

# Starting weights from docs/architecture-v2.md section 9; to be tuned by backtest.
WEIGHTS: dict[str, float] = {
    "trend-hunter": 0.35,
    "pattern-hunter": 0.30,
    "volatility-analyst": 0.25,
    "market-analyst": 0.10,
}
CONTEXT_ONLY = {"market-analyst"}
ENTRY_THRESHOLD = 0.25
CONFLICT_RATIO = 0.5


class RuleDecisionEngine:
    def __init__(
        self,
        weights: dict[str, float] | None = None,
        entry_threshold: float = ENTRY_THRESHOLD,
        conflict_ratio: float = CONFLICT_RATIO,
    ) -> None:
        self.weights = weights or WEIGHTS
        self.entry_threshold = entry_threshold
        self.conflict_ratio = conflict_ratio

    def decide(
        self,
        signals: Sequence[Signal],
        regime: RegimeMap,
        volatility: VolatilityState,
        account: AccountState,
    ) -> Decision:
        cycle_id = signals[0].cycleId if signals else "unknown"
        symbol = signals[0].symbol if signals else "unknown"

        def hold(rationale: str, cited: Sequence[Signal] = ()) -> Decision:
            return Decision(
                cycleId=cycle_id,
                symbol=symbol,
                action="HOLD",
                confidence=0.0,
                citedSignals=[s.agentId for s in cited],
                rationale=rationale,
                requiresCritic=False,
            )

        if not signals:
            return hold("No signals were produced this cycle.")
        bad = [s for s in signals if s.dataQuality != "OK"]
        if bad:
            return hold(
                f"Data quality is {bad[0].dataQuality} for {', '.join(s.agentId for s in bad)}; "
                "holding until inputs are clean.",
                bad,
            )

        eligible = [
            s
            for s in signals
            if s.direction != "NEUTRAL"
            and s.regimeOk
            and s.conviction > 0
            and s.agentId in self.weights
        ]
        if not eligible:
            return hold("Blackout: no regime-consistent directional signal this cycle.")
        if all(s.agentId in CONTEXT_ONLY for s in eligible):
            return hold("Only the context module has a view; context alone never opens a trade.")

        long_side = [s for s in eligible if s.direction == "LONG"]
        short_side = [s for s in eligible if s.direction == "SHORT"]
        long_score = sum(self.weights[s.agentId] * s.conviction for s in long_side)
        short_score = sum(self.weights[s.agentId] * s.conviction for s in short_side)
        support, against = max(long_score, short_score), min(long_score, short_score)
        if against > 0 and against >= self.conflict_ratio * support:
            return hold(
                f"Conflicting signals: long {long_score:.3f} vs short {short_score:.3f}.",
                eligible,
            )

        net = long_score - short_score
        total_weight = sum(self.weights.values())
        confidence = round(min(1.0, abs(net) / total_weight), 4)
        side = long_side if net > 0 else short_side
        if confidence < self.entry_threshold:
            return hold(
                f"Net score {confidence:.3f} is below the {self.entry_threshold:.2f} entry "
                "threshold.",
                side,
            )

        action = "ENTER_LONG" if net > 0 else "ENTER_SHORT"
        direction_word = "long" if net > 0 else "short"
        names = ", ".join(s.agentId for s in side)
        return Decision(
            cycleId=cycle_id,
            symbol=symbol,
            action=action,
            confidence=confidence,
            citedSignals=[s.agentId for s in side],
            rationale=(
                f"Weighted {direction_word} score {confidence:.3f} from {names} clears the "
                f"{self.entry_threshold:.2f} threshold. Structure {regime.structure}, "
                f"volatility {volatility.regime}."
            ),
            requiresCritic=True,
        )
