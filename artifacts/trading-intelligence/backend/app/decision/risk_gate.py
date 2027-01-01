"""RiskGate: hard limits in code with an absolute veto (architecture v2, section 4.2).

Position size is created here and nowhere else:
    size% = min(0.5, settings.riskPerTradePercent) * vol_multiplier
then cut further so that today's worst-case loss stays within min(2.0, settings.daily limit).
New trades are also vetoed once the account's drawdown from its equity peak reaches
settings.maxDrawdownPercent (a circuit breaker; it does not close positions already open).
The gate does not need a DecisionEngine to work: it checks whatever Decision it is given.
"""

import math

from app.domain.schemas import (
    AccountState,
    Decision,
    RiskSettings,
    Verdict,
    VolatilityRegime,
    VolatilityState,
)

HARD_RISK_PER_TRADE_PCT = 0.5
HARD_DAILY_LOSS_PCT = 2.0
# Smaller than this is not worth a trade; veto rather than open dust positions.
MIN_SIZE_PCT = 0.05

_SIZE_MULTIPLIER: dict[VolatilityRegime, float] = {
    "low": 1.0,
    "normal": 1.0,
    "high": 0.5,
    "extreme": 0.25,
}


def size_multiplier_for(regime: VolatilityRegime) -> float:
    return _SIZE_MULTIPLIER[regime]


def _floor(value: float, places: int = 4) -> float:
    factor = 10**places
    return math.floor(value * factor) / factor


class HardRiskGate:
    def check(
        self,
        decision: Decision,
        volatility: VolatilityState,
        account: AccountState,
        settings: RiskSettings,
    ) -> Verdict:
        reasons: list[str] = []
        multiplier = size_multiplier_for(volatility.regime)

        def veto(reason: str) -> Verdict:
            return Verdict(
                approved=False,
                finalSizePercent=0.0,
                finalRiskAmount=0.0,
                sizeMultiplier=multiplier,
                reasons=[*reasons, reason],
                vetoReason=reason,
            )

        if decision.action == "HOLD":
            return veto("Decision is HOLD; nothing to size.")

        if account.openPositions >= settings.maxOpenPositions:
            return veto(
                f"{account.openPositions} positions open; limit is {settings.maxOpenPositions}."
            )

        if account.drawdownPercent >= settings.maxDrawdownPercent:
            return veto(
                f"Drawdown {account.drawdownPercent:.2f}% has reached the "
                f"{settings.maxDrawdownPercent:.2f}% limit; no new trades until it "
                "recovers or a person resets it."
            )

        daily_limit = min(HARD_DAILY_LOSS_PCT, settings.dailyLossLimitPercent)
        realised_loss = max(0.0, -account.dayPnlPercent)
        used = realised_loss + account.openRiskPercent
        remaining = daily_limit - used
        reasons.append(
            f"Daily budget {daily_limit:.2f}%: {realised_loss:.2f}% lost today + "
            f"{account.openRiskPercent:.2f}% open risk; {max(0.0, remaining):.2f}% left."
        )
        if remaining <= 0:
            return veto("Daily loss limit reached; no new risk today.")

        per_trade = min(HARD_RISK_PER_TRADE_PCT, settings.riskPerTradePercent)
        size = per_trade * multiplier
        reasons.append(
            f"Base {per_trade:.2f}% x {multiplier:.2f} ({volatility.regime} volatility) "
            f"= {size:.4f}%."
        )
        if size > remaining:
            reasons.append(f"Downsized from {size:.4f}% to the remaining daily {remaining:.4f}%.")
            size = remaining

        size = _floor(min(size, HARD_RISK_PER_TRADE_PCT))
        if size < MIN_SIZE_PCT:
            return veto(f"Size {size:.4f}% is below the {MIN_SIZE_PCT:.2f}% minimum.")

        return Verdict(
            approved=True,
            finalSizePercent=size,
            finalRiskAmount=_floor(account.equity * size / 100, 2),
            sizeMultiplier=multiplier,
            reasons=reasons,
            vetoReason=None,
        )
