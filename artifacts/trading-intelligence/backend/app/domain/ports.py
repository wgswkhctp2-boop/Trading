from collections.abc import Sequence
from typing import Protocol

from app.domain.quotes import Quote
from app.domain.schemas import (
    AccountState,
    AnalyticsReport,
    CriticReview,
    Decision,
    ExecutionReport,
    MarketCandle,
    MarketSnapshot,
    RegimeMap,
    RiskSettings,
    RiskSettingsInput,
    Signal,
    Verdict,
    VolatilityState,
)


class MarketDataProvider(Protocol):
    def get_snapshot(self, symbol: str, interval: str) -> MarketSnapshot: ...


class RiskSettingsRepository(Protocol):
    def get(self) -> RiskSettings: ...

    def save(self, settings: RiskSettingsInput) -> RiskSettings: ...


class StrategyRunner(Protocol):
    def run(self, strategy_id: str, symbol: str, interval: str, starting_capital: float): ...


# --- Architecture v2 ports --------------------------------------------------------------


class MarketDataUnavailable(RuntimeError):
    """A real price source failed. The cycle stops; simulated prices never take its place."""


class CandleSource(Protocol):
    """Supplies the 15m OHLC series a pipeline cycle runs on."""

    def get_candles(self, symbol: str, count: int) -> list[MarketCandle]: ...


class QuoteProvider(Protocol):
    """Current bid, ask and last price with their time. Used by the paper broker."""

    def get_quote(self, symbol: str) -> Quote: ...


class AccountSource(Protocol):
    def get_account_state(self) -> AccountState: ...


class SignalSource(Protocol):
    """Deterministic analytics: same candles in, same report out. No LLM."""

    def compute(
        self, candles: Sequence[MarketCandle], symbol: str, cycle_id: str
    ) -> AnalyticsReport: ...


class DecisionEngine(Protocol):
    def decide(
        self,
        signals: Sequence[Signal],
        regime: RegimeMap,
        volatility: VolatilityState,
        account: AccountState,
    ) -> Decision: ...


class Critic(Protocol):
    """Advisory review of an entry candidate. May only lower confidence or veto."""

    def review(self, decision: Decision, report: AnalyticsReport) -> CriticReview: ...


class RiskGate(Protocol):
    def check(
        self,
        decision: Decision,
        volatility: VolatilityState,
        account: AccountState,
        settings: RiskSettings,
    ) -> Verdict: ...


class ExecutionSink(Protocol):
    """Receives approved decisions.

    DemoSink records them; PaperSink opens simulated positions. Neither reaches a real broker.
    ``regime`` carries the ATR that stop distances are based on.
    """

    def submit(
        self, decision: Decision, verdict: Verdict, regime: RegimeMap
    ) -> ExecutionReport: ...
