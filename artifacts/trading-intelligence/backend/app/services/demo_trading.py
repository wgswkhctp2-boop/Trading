import hashlib
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.agents.pipeline import PipelineResult, analysis_pipeline
from app.agents.registry import AgentUpdate, build_agents, build_collaboration
from app.domain.schemas import (
    AccountSnapshot,
    AgentMessage,
    BacktestInput,
    BacktestResult,
    DashboardSnapshot,
    EquityPoint,
    IntegrationStatus,
    MarketCandle,
    MarketSnapshot,
    OpenPosition,
    RiskSettings,
    RiskSettingsInput,
    SystemStatus,
    TradeRecord,
    TradingAgent,
    TradingSignal,
    TradingStrategy,
)
from app.services.backtest import STRATEGIES as BACKTEST_STRATEGIES
from app.services.backtest import run_backtest as simulate_backtest
from app.services.indicators import IndicatorSet, compute_indicators

Clock = Callable[[], datetime]

_SERIES_BARS = 240
_REFERENCE_INSTRUMENT = "SPY"
_REFERENCE_INTERVAL = "1M"
_CHART_BARS = 48

_BALANCE = 100_000.0
_EQUITY = 100_060.32
_DAY_PNL_PERCENT = 0.14


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _bucket(now: datetime, minutes: int = 5) -> datetime:
    """Zaokrągla czas w dół do koszyka, żeby demo było powtarzalne, ale żywe."""
    return now.replace(minute=now.minute - now.minute % minutes, second=0, microsecond=0)


@dataclass(frozen=True)
class Instrument:
    id: str
    name: str
    base_price: float
    aliases: tuple[str, ...] = ()
    volatility: float = 1.0  # relative amplitude of the generated series


# Kanoniczne identyfikatory instrumentów; aliasy są akceptowane tylko na wejściu.
INSTRUMENTS: tuple[Instrument, ...] = (
    Instrument("SPX", "US 500 Index", 5_280.0, ("SPX500", "US500"), 0.9),
    Instrument("SPY", "SPDR S&P 500 ETF", 590.0, volatility=0.9),
    Instrument("QQQ", "Invesco QQQ Trust", 510.0, volatility=1.1),
    Instrument("EURUSD", "Euro / US Dollar", 1.084, ("EUR/USD",), 0.5),
    Instrument("BTC-USD", "Bitcoin / US Dollar", 67_500.0, ("BTCUSD", "XBTUSD"), 2.4),
    Instrument("ETH-USD", "Ethereum / US Dollar", 3_200.0, ("ETHUSD",), 2.8),
    Instrument("NVDA", "NVIDIA", 124.0, volatility=1.9),
    Instrument("AAPL", "Apple", 223.0, volatility=1.2),
)

_LOOKUP: dict[str, Instrument] = {
    alias.upper(): instrument
    for instrument in INSTRUMENTS
    for alias in (instrument.id, *instrument.aliases)
}

_POSITION_SPECS: tuple[tuple[str, str, str, float, float, float, float, timedelta], ...] = (
    ("position-demo-1", "SPX", "LONG", 0.8, 5238.4, 5271.8, 26.72, timedelta(hours=3, minutes=20)),
    ("position-demo-2", "EURUSD", "SHORT", 12000, 1.0872, 1.0844, 33.6, timedelta(hours=1, minutes=45)),
)

_STRATEGIES: tuple[TradingStrategy, ...] = (
    TradingStrategy(
        id="trend-pullback",
        name="Trend Pullback",
        description="Illustrative pullback rules with a volatility filter.",
        status="PAPER",
        symbols=["SPX", "NVDA"],
        winRate=58.4,
        profitFactor=1.42,
        maxDrawdown=6.8,
        tradesCount=124,
    ),
    TradingStrategy(
        id="range-reversion",
        name="Range Reversion",
        description="Example mean-reversion rules for range-bound conditions.",
        status="RESEARCH",
        symbols=["EURUSD", "AAPL"],
        winRate=54.1,
        profitFactor=1.18,
        maxDrawdown=8.2,
        tradesCount=86,
    ),
    TradingStrategy(
        id="volatility-breakout",
        name="Volatility Breakout",
        description="A sample breakout hypothesis with a strict risk budget.",
        status="PAUSED",
        symbols=["BTC-USD", "SPX"],
        winRate=49.7,
        profitFactor=1.26,
        maxDrawdown=11.4,
        tradesCount=203,
    ),
)

_TRADE_SPECS: tuple[
    tuple[str, str, str, float, float, float, float, timedelta, timedelta, str], ...
] = (
    (
        "demo-trade-001",
        "SPX",
        "LONG",
        0.5,
        5211.4,
        5230.2,
        9.4,
        timedelta(days=1, hours=3),
        timedelta(days=1, hours=1),
        "WIN",
    ),
    (
        "demo-trade-002",
        "EURUSD",
        "SHORT",
        8000,
        1.0901,
        1.0915,
        -11.2,
        timedelta(days=2, hours=5),
        timedelta(days=2, hours=2),
        "LOSS",
    ),
    (
        "demo-trade-003",
        "NVDA",
        "LONG",
        3,
        120.2,
        123.6,
        10.2,
        timedelta(days=3, hours=4),
        timedelta(days=3, hours=1),
        "WIN",
    ),
    (
        "demo-trade-004",
        "BTC-USD",
        "SHORT",
        0.02,
        68_200,
        67_940,
        5.2,
        timedelta(days=4, hours=6),
        timedelta(days=4, hours=4),
        "WIN",
    ),
)


def resolve_instrument(symbol: str) -> Instrument:
    """Zwraca instrument po identyfikatorze kanonicznym lub aliasie."""
    return _LOOKUP[symbol.strip().upper()]


def _signal_id(instrument_id: str) -> str:
    return f"signal-{instrument_id.lower().replace('-', '_')}"


class DemoTradingService:
    """Deterministic demo responses; never accesses a broker or live data source."""

    def __init__(self, clock: Clock = _utc_now) -> None:
        self._clock = clock
        self._risk_settings = RiskSettings(
            riskPerTradePercent=0.5,
            dailyLossLimitPercent=2.0,
            maxDrawdownPercent=8.0,
            maxOpenPositions=4,
            executionEnabled=False,
        )
        # Pipeline output is cached per five-minute bucket, so repeated requests
        # within a bucket return identical analysis while the demo still moves on.
        self._analysis_cache: dict[tuple[str, str], tuple[datetime, PipelineResult]] = {}

    def now(self) -> datetime:
        return self._clock()

    # ------------------------------------------------------------- portfolio

    def _demo_positions(self, now: datetime) -> list[OpenPosition]:
        return [
            OpenPosition(
                id=position_id,
                symbol=symbol,
                side=side,
                quantity=quantity,
                entryPrice=entry_price,
                markPrice=mark_price,
                pnl=pnl,
                openedAt=now - age,
            )
            for position_id, symbol, side, quantity, entry_price, mark_price, pnl, age in _POSITION_SPECS
        ]

    @staticmethod
    def _exposure_percent(positions: list[OpenPosition], equity: float) -> float:
        if equity <= 0:
            return 0.0
        notional = sum(position.quantity * position.markPrice for position in positions)
        return notional / equity * 100

    def get_dashboard(self) -> DashboardSnapshot:
        now = self.now()
        curve = [
            EquityPoint(
                timestamp=now - timedelta(days=(29 - index)),
                value=_BALANCE + (index * 24.7) + (math.sin(index / 2.7) * 460),
            )
            for index in range(30)
        ]
        positions = self._demo_positions(now)
        return DashboardSnapshot(
            updatedAt=now,
            account=AccountSnapshot(
                currency="USD",
                balance=_BALANCE,
                equity=_EQUITY,
                dayPnl=142.18,
                dayPnlPercent=_DAY_PNL_PERCENT,
                openPositions=len(positions),
                riskUsedPercent=round(self._exposure_percent(positions, _EQUITY), 1),
            ),
            equityCurve=curve,
            positions=positions,
            signals=self.get_signals(),
        )

    # --------------------------------------------------------------- analysis

    def _analysis(self, instrument: Instrument, interval: str = "1D") -> PipelineResult:
        now = self.now()
        bucket = _bucket(now)
        key = (instrument.id, interval)
        cached = self._analysis_cache.get(key)
        if cached is not None and cached[0] == bucket:
            return cached[1]

        snapshot, indicators = self._market_bundle(instrument, interval, now)
        positions = self._demo_positions(now)
        result = analysis_pipeline.run(
            snapshot,
            indicators,
            self._risk_settings,
            open_positions=len(positions),
            risk_used_percent=self._exposure_percent(positions, _EQUITY),
            day_pnl_percent=_DAY_PNL_PERCENT,
        )
        self._analysis_cache[key] = (bucket, result)
        return result

    def get_signals(self, interval: str = "1D") -> list[TradingSignal]:
        bucket = _bucket(self.now())
        signals = [
            TradingSignal(
                id=_signal_id(instrument.id),
                symbol=instrument.id,
                direction=result.direction,  # type: ignore[arg-type]
                timeframe=interval,
                confidence=round(result.confidence, 1),
                rationale=result.summary,
                createdAt=bucket,
            )
            for instrument in INSTRUMENTS
            for result in (self._analysis(instrument, interval),)
        ]
        return sorted(signals, key=lambda signal: signal.confidence, reverse=True)

    def get_agents(self) -> list[TradingAgent]:
        now = self.now()
        results = [self._analysis(instrument) for instrument in INSTRUMENTS]
        focus = max(
            INSTRUMENTS,
            key=lambda instrument: abs(self._analysis(instrument).bias),
        )
        focus_result = self._analysis(focus)
        updates: dict[str, AgentUpdate] = {}

        for agent_id in (
            "market-analyst",
            "trend-hunter",
            "pattern-hunter",
            "volatility-analyst",
            "risk-manager",
            "critic",
            "master",
        ):
            verdicts = [
                next(verdict for verdict in result.verdicts if verdict.agent_id == agent_id)
                for result in results
            ]
            focus_verdict = next(
                verdict for verdict in focus_result.verdicts if verdict.agent_id == agent_id
            )
            mean_confidence = sum(v.confidence for v in verdicts) / len(verdicts)
            longs = sum(1 for result in results if result.direction == "LONG_BIAS")
            shorts = sum(1 for result in results if result.direction == "SHORT_BIAS")
            if agent_id == "risk-manager":
                gated = sum(1 for v in verdicts if v.influence < 1.0)
                status = "PAUSED" if gated else "MONITORING"
            elif agent_id in {"master", "critic"}:
                status = "ANALYZING"
            else:
                status = (
                    "ANALYZING"
                    if abs(focus_verdict.bias) > 0.1 or mean_confidence >= 62
                    else "MONITORING"
                )
            updates[agent_id] = AgentUpdate(
                status=status,
                confidence=mean_confidence,
                summary=(
                    f"{focus.id}: {focus_verdict.rationale} Desk: {longs} long / "
                    f"{shorts} short across {len(results)} instruments."
                ),
            )
        return build_agents(now, updates)

    def get_collaboration(self) -> list[AgentMessage]:
        focus = max(
            INSTRUMENTS,
            key=lambda instrument: abs(self._analysis(instrument).bias),
        )
        result = self._analysis(focus)
        messages = build_collaboration(self.now(), result.verdicts)
        return [
            message
            if message.message.startswith(focus.id)
            else message.model_copy(update={"message": f"{focus.id} · {message.message}"})
            for message in messages
        ]

    # ----------------------------------------------------------------- market

    def _candles(
        self, instrument: Instrument, interval: str, now: datetime
    ) -> list[MarketCandle]:
        """Deterministyczna seria świec dla danego dnia i interwału."""
        bucket = _bucket(now)
        # Seed zależy od dnia, więc seria jest stabilna w ciągu dnia,
        # ale znaczniki czasu przesuwają się wraz z upływem czasu.
        seed = f"{instrument.id}:{interval}:{bucket.date().isoformat()}".encode("utf-8")
        rng = random.Random(int(hashlib.sha256(seed).hexdigest()[:8], 16))
        step = {"1D": timedelta(hours=1), "1W": timedelta(hours=4), "1M": timedelta(days=1)}[
            interval
        ]
        base_price = instrument.base_price
        amplitude = instrument.volatility
        current = base_price
        candles: list[MarketCandle] = []
        for index in range(_SERIES_BARS):
            drift = math.sin(index / 4.0) * base_price * 0.0012 * amplitude
            movement = rng.uniform(-0.0018, 0.0018) * base_price * amplitude
            open_price = current
            close_price = max(base_price * 0.75, open_price + drift + movement)
            high_price = (
                max(open_price, close_price)
                + rng.uniform(0.0002, 0.0012) * base_price * amplitude
            )
            low_price = (
                min(open_price, close_price)
                - rng.uniform(0.0002, 0.0012) * base_price * amplitude
            )
            candles.append(
                MarketCandle(
                    timestamp=bucket - step * (_SERIES_BARS - 1 - index),
                    open=round(open_price, 5),
                    high=round(high_price, 5),
                    low=round(low_price, 5),
                    close=round(close_price, 5),
                )
            )
            current = close_price
        return candles

    def _market_bundle(
        self, instrument: Instrument, interval: str, now: datetime
    ) -> tuple[MarketSnapshot, IndicatorSet]:
        candles = self._candles(instrument, interval, now)
        indicators = compute_indicators(candles)
        snapshot = MarketSnapshot(
            symbol=instrument.id,
            name=instrument.name,
            interval=interval,  # type: ignore[arg-type]
            candles=candles[-_CHART_BARS:],
            indicators=indicators.as_api(),
        )
        return snapshot, indicators

    def get_market(self, symbol: str, interval: str) -> MarketSnapshot:
        snapshot, _ = self._market_bundle(resolve_instrument(symbol), interval, self.now())
        return snapshot

    # -------------------------------------------------------------- backtests

    def run_backtest(self, request: BacktestInput) -> BacktestResult:
        if request.strategyId not in BACKTEST_STRATEGIES:
            raise KeyError(request.strategyId)
        instrument = resolve_instrument(request.symbol)
        candles = self._candles(instrument, request.interval, self.now())
        outcome = simulate_backtest(request.strategyId, candles, request.startingCapital)
        return BacktestResult(
            strategyId=request.strategyId,
            symbol=instrument.id,
            netReturnPercent=outcome.net_return_percent,
            winRate=outcome.win_rate,
            maxDrawdownPercent=outcome.max_drawdown_percent,
            tradesCount=outcome.trades_count,
            equityCurve=[
                EquityPoint(timestamp=timestamp, value=value)
                for timestamp, value in outcome.equity_curve
            ],
        )

    # ------------------------------------------------------------------- misc

    def get_strategies(self) -> list[TradingStrategy]:
        """Katalog strategii z metrykami policzonymi na referencyjnej serii."""
        reference = resolve_instrument(_REFERENCE_INSTRUMENT)
        candles = self._candles(reference, _REFERENCE_INTERVAL, self.now())
        catalogue: list[TradingStrategy] = []
        for spec in _STRATEGIES:
            outcome = simulate_backtest(spec.id, candles, _BALANCE)
            gross_profit = sum(trade.pnl for trade in outcome.trades if trade.pnl > 0)
            gross_loss = -sum(trade.pnl for trade in outcome.trades if trade.pnl < 0)
            if gross_loss > 0:
                profit_factor = round(min(gross_profit / gross_loss, 9.99), 2)
            else:
                profit_factor = 9.99 if gross_profit > 0 else 0.0
            catalogue.append(
                spec.model_copy(
                    update={
                        "winRate": outcome.win_rate,
                        "profitFactor": profit_factor,
                        "maxDrawdown": outcome.max_drawdown_percent,
                        "tradesCount": outcome.trades_count,
                    }
                )
            )
        return catalogue

    def get_trades(self) -> list[TradeRecord]:
        now = self.now()
        return [
            TradeRecord(
                id=trade_id,
                symbol=symbol,
                side=side,
                quantity=quantity,
                entryPrice=entry_price,
                exitPrice=exit_price,
                pnl=pnl,
                openedAt=now - opened_age,
                closedAt=now - closed_age,
                result=result,
            )
            for (
                trade_id,
                symbol,
                side,
                quantity,
                entry_price,
                exit_price,
                pnl,
                opened_age,
                closed_age,
                result,
            ) in _TRADE_SPECS
        ]

    def get_risk_settings(self) -> RiskSettings:
        return self._risk_settings

    def update_risk_settings(self, settings: RiskSettingsInput) -> RiskSettings:
        self._risk_settings = RiskSettings(
            **settings.model_dump(),
            executionEnabled=False,
        )
        # Guardrails feed the risk gate, so cached analysis is no longer valid.
        self._analysis_cache.clear()
        return self._risk_settings

    def get_system_status(self) -> SystemStatus:
        return SystemStatus(
            integrations=[
                IntegrationStatus(
                    name="Python API",
                    status="READY",
                    note="Serving simulated demo responses.",
                ),
                IntegrationStatus(
                    name="Analysis pipeline",
                    status="READY",
                    note="Deterministic agent votes computed from generated candles.",
                ),
                IntegrationStatus(
                    name="PostgreSQL",
                    status="NOT_CONFIGURED",
                    note="A repository interface is scaffolded; demo records are in memory.",
                ),
                IntegrationStatus(
                    name="LangGraph",
                    status="PLANNED",
                    note="Optional agent orchestration package is not installed or active.",
                ),
                IntegrationStatus(
                    name="XGBoost",
                    status="PLANNED",
                    note="Optional research dependency; no trained model is included.",
                ),
                IntegrationStatus(
                    name="PyTorch",
                    status="PLANNED",
                    note="Optional research dependency; no trained model is included.",
                ),
                IntegrationStatus(
                    name="MetaTrader 5",
                    status="NOT_CONFIGURED",
                    note="No broker connection exists; order execution is disabled.",
                ),
            ],
        )


demo_trading_service = DemoTradingService()
