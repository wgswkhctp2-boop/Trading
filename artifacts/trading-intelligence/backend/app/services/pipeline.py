"""One pipeline cycle (architecture v2, section 4.3).

analytics -> decision engine -> [critic, only on an entry candidate, only if enabled]
-> risk gate -> execution sink (DemoSink here; app/paper wires its own simulated account).
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from app.analytics import AnalyticsSignalSource
from app.connectors.capital_com import EPICS, CapitalComCandleSource
from app.core.settings import Settings, settings
from app.decision.engine import RuleDecisionEngine
from app.decision.llm_critic import ClaudeCritic, apply_review
from app.decision.risk_gate import HardRiskGate
from app.domain.ports import (
    AccountSource,
    CandleSource,
    Critic,
    DecisionEngine,
    ExecutionSink,
    RiskGate,
    SignalSource,
)
from app.domain.schemas import CriticReview, PipelineRun, PriceDataLabel, RiskSettings
from app.services.demo_trading import DemoSink, demo_trading_service

logger = logging.getLogger(__name__)

CANDLES_PER_CYCLE = 300


class TradingPipeline:
    def __init__(
        self,
        candles: CandleSource,
        account: AccountSource,
        signal_source: SignalSource,
        engine: DecisionEngine,
        risk_gate: RiskGate,
        sink: ExecutionSink,
        risk_settings: Callable[[], RiskSettings],
        critic: Critic | None = None,
        entry_threshold: float | None = None,
        data_label: PriceDataLabel = "SIMULATED",
    ) -> None:
        self.candles = candles
        self.account = account
        self.signal_source = signal_source
        self.engine = engine
        self.risk_gate = risk_gate
        self.sink = sink
        self.risk_settings = risk_settings
        self.critic = critic
        self.data_label = data_label
        self.entry_threshold = (
            entry_threshold
            if entry_threshold is not None
            else getattr(engine, "entry_threshold", 0.0)
        )

    def run(self, symbol: str) -> PipelineRun:
        symbol = symbol.upper()
        series = self.candles.get_candles(symbol, CANDLES_PER_CYCLE)
        cycle_id = f"{symbol}-{series[-1].timestamp:%Y%m%dT%H%M}" if series else f"{symbol}-empty"
        report = self.signal_source.compute(series, symbol, cycle_id)
        account = self.account.get_account_state()

        decision = self.engine.decide(report.signals, report.regime, report.volatility, account)

        review: CriticReview | None = None
        if decision.action != "HOLD" and decision.requiresCritic and self.critic is not None:
            review = self.critic.review(decision, report)
            decision = apply_review(decision, review, self.entry_threshold)

        verdict = self.risk_gate.check(decision, report.volatility, account, self.risk_settings())
        execution = (
            self.sink.submit(decision, verdict, report.regime) if verdict.approved else None
        )

        logger.info(
            "cycle=%s action=%s confidence=%.4f critic=%s approved=%s size=%.4f%%",
            cycle_id,
            decision.action,
            decision.confidence,
            review.verdict if review else "off",
            verdict.approved,
            verdict.finalSizePercent,
        )
        return PipelineRun(
            cycleId=cycle_id,
            symbol=symbol,
            ts=report.ts,
            dataLabel=self.data_label,
            signals=[s.model_copy(update={"dataLabel": self.data_label}) for s in report.signals],
            regime=report.regime,
            volatility=report.volatility,
            decision=decision,
            critic=review,
            verdict=verdict,
            execution=execution,
        )


def build_critic() -> Critic | None:
    """The critic exists only when AGENTS_ENABLED=true; otherwise there is no LLM in the path."""
    return ClaudeCritic(settings.critic_model) if settings.agents_enabled else None


def build_demo_pipeline(critic: Critic | None = None) -> TradingPipeline:
    return TradingPipeline(
        candles=demo_trading_service,
        account=demo_trading_service,
        signal_source=AnalyticsSignalSource(),
        engine=RuleDecisionEngine(),
        risk_gate=HardRiskGate(),
        sink=DemoSink(),
        risk_settings=demo_trading_service.get_risk_settings,
        critic=critic,
    )


def build_live_price_pipeline(
    candles: CandleSource,
    critic: Critic | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> TradingPipeline:
    """Real fx prices in; the demo account, the same risk gate and DemoSink stay in place."""
    return TradingPipeline(
        candles=candles,
        account=demo_trading_service,
        signal_source=AnalyticsSignalSource(calendar="fx", clock=clock),
        engine=RuleDecisionEngine(),
        risk_gate=HardRiskGate(),
        sink=DemoSink(),
        risk_settings=demo_trading_service.get_risk_settings,
        critic=critic,
        data_label="LIVE_PRICES",
    )


def build_live_pipelines(config: Settings, critic: Critic | None) -> dict[str, TradingPipeline]:
    """Pipelines on real prices, by symbol. Empty unless MARKET_DATA_SOURCE=capital."""
    if config.market_data_source != "capital":
        return {}
    source = CapitalComCandleSource(
        config.capital_api_key, config.capital_identifier, config.capital_api_password
    )
    pipeline = build_live_price_pipeline(source, critic)
    return {symbol: pipeline for symbol in EPICS}


_critic = build_critic()
demo_pipeline = build_demo_pipeline(_critic)
live_pipelines = build_live_pipelines(settings, _critic)


def pipeline_for(symbol: str) -> TradingPipeline:
    return live_pipelines.get(symbol.upper(), demo_pipeline)
