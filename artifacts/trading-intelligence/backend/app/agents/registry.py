import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.agents.verdicts import Verdict
from app.domain.schemas import AgentMessage, TradingAgent

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentUpdate:
    """Live values computed by the analysis pipeline for one agent."""

    status: str
    confidence: float
    summary: str


# Tożsamość agentów i wartości domyślne, używane gdy potok nie ma jeszcze wyniku.
_AGENT_SPECS: tuple[tuple[str, str, str, str, float, str, timedelta], ...] = (
    (
        "master",
        "Master Agent",
        "Coordination and decision synthesis",
        "ANALYZING",
        82,
        "Weights specialist votes into the composite research signal.",
        timedelta(seconds=5),
    ),
    (
        "market-analyst",
        "Market Analyst",
        "Market structure",
        "MONITORING",
        76,
        "Reads price location against EMA 50 in ATR units.",
        timedelta(minutes=2),
    ),
    (
        "trend-hunter",
        "Trend Hunter",
        "Momentum and reversals",
        "ANALYZING",
        71,
        "Compares EMA 20 against EMA 50 and checks RSI for exhaustion.",
        timedelta(minutes=1),
    ),
    (
        "pattern-hunter",
        "Pattern Hunter",
        "Technical patterns",
        "MONITORING",
        68,
        "Counts higher highs and higher lows over the last ten candles.",
        timedelta(minutes=4),
    ),
    (
        "volatility-analyst",
        "Volatility Analyst",
        "Volatility regimes",
        "MONITORING",
        79,
        "Tracks ATR expansion and contraction without a directional claim.",
        timedelta(minutes=3),
    ),
    (
        "strategy-researcher",
        "Strategy Researcher",
        "Strategy experiments",
        "IDLE",
        64,
        "Maintains sample strategies for the demo backtest flow.",
        timedelta(minutes=8),
    ),
    (
        "risk-manager",
        "Risk Manager",
        "Exposure and guardrails",
        "MONITORING",
        96,
        "Gates every composite against position and drawdown limits.",
        timedelta(seconds=12),
    ),
    (
        "critic",
        "Critic Agent",
        "Contradiction checks",
        "ANALYZING",
        88,
        "Measures disagreement between specialists before publishing a signal.",
        timedelta(seconds=8),
    ),
)


def build_agents(
    now: datetime,
    updates: Mapping[str, AgentUpdate] | None = None,
) -> list[TradingAgent]:
    overrides = updates or {}
    agents: list[TradingAgent] = []
    for agent_id, name, specialty, status, confidence, summary, age in _AGENT_SPECS:
        update = overrides.get(agent_id)
        agents.append(
            TradingAgent(
                id=agent_id,
                name=name,
                specialty=specialty,
                status=update.status if update else status,  # type: ignore[arg-type]
                confidence=round(update.confidence, 1) if update else confidence,
                summary=update.summary if update else summary,
                lastRun=now - age,
            )
        )
    return agents


def build_collaboration(now: datetime, verdicts: Sequence[Verdict]) -> list[AgentMessage]:
    """Turns one pipeline run into a chronological debate, newest first."""
    messages: list[AgentMessage] = []
    for index, verdict in enumerate(reversed(verdicts)):
        messages.append(
            AgentMessage(
                id=f"message-{verdict.agent_id}",
                agentId=verdict.agent_id,
                agentName=verdict.agent_name,
                message=verdict.rationale,
                sentiment=verdict.sentiment,
                createdAt=now - timedelta(seconds=15 * index),
            )
        )
    return messages


def log_agent_roster(agents: Sequence[TradingAgent] | None = None) -> None:
    roster = list(agents) if agents is not None else build_agents(datetime.now(UTC))
    logger.info(
        "Multi-agent research roster (%d): %s",
        len(roster),
        ", ".join(f"{agent.name} [{agent.status}]" for agent in roster),
    )
