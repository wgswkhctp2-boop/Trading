import hashlib
import math
import random
from datetime import UTC, datetime, timedelta

from app.agents.registry import AGENTS, COLLABORATION
from app.core.settings import settings as app_settings
from app.domain.schemas import (
    AccountSnapshot,
    AccountState,
    AgentMessage,
    BacktestInput,
    BacktestResult,
    DashboardSnapshot,
    Decision,
    EquityPoint,
    ExecutionReport,
    IntegrationStatus,
    MarketCandle,
    MarketIndicator,
    MarketSnapshot,
    OpenPosition,
    RegimeMap,
    RiskSettings,
    RiskSettingsInput,
    SystemStatus,
    TradeRecord,
    TradingAgent,
    TradingSignal,
    TradingStrategy,
    Verdict,
)
from app.services.demo_backtest import STRATEGIES, build_series
from app.services.demo_backtest import run_backtest as simulate

_NOW = datetime.now(UTC)
_SERIES_BARS = 240
_CHART_BARS = 48
_SYMBOLS = {
    "SPX": ("US 500 Index", 5_280.0),
    "SPY": ("SPDR S&P 500 ETF", 590.0),
    "QQQ": ("Invesco QQQ Trust", 510.0),
    "EURUSD": ("Euro / US Dollar", 1.084),
    "BTCUSD": ("Bitcoin / US Dollar", 67_500.0),
    "BTC-USD": ("Bitcoin / US Dollar", 67_500.0),
    "ETH-USD": ("Ethereum / US Dollar", 3_200.0),
    "NVDA": ("NVIDIA", 124.0),
    "AAPL": ("Apple", 223.0),
}

_SIGNALS = [
    TradingSignal(
        id="signal-spy",
        symbol="SPY",
        direction="LONG_BIAS",
        timeframe="1D",
        confidence=72,
        rationale="Generated demo candles show an illustrative trend condition; not a recommendation.",
        createdAt=_NOW - timedelta(minutes=1),
    ),
    TradingSignal(
        id="signal-1",
        symbol="SPX",
        direction="LONG_BIAS",
        timeframe="1D",
        confidence=76,
        rationale="Illustrative trend alignment in generated demo candles; not a recommendation.",
        createdAt=_NOW - timedelta(minutes=2),
    ),
    TradingSignal(
        id="signal-2",
        symbol="EURUSD",
        direction="NEUTRAL",
        timeframe="4H",
        confidence=58,
        rationale="The generated series is mixed; no actionable conclusion is implied.",
        createdAt=_NOW - timedelta(minutes=9),
    ),
    TradingSignal(
        id="signal-3",
        symbol="BTCUSD",
        direction="SHORT_BIAS",
        timeframe="1D",
        confidence=63,
        rationale="Example volatility pressure from simulated values; not a recommendation.",
        createdAt=_NOW - timedelta(minutes=17),
    ),
    TradingSignal(
        id="signal-4",
        symbol="NVDA",
        direction="LONG_BIAS",
        timeframe="1D",
        confidence=69,
        rationale="Sample momentum condition only; all prices are generated for demo mode.",
        createdAt=_NOW - timedelta(minutes=23),
    ),
]

_POSITIONS = [
    OpenPosition(
        id="position-demo-1",
        symbol="SPX",
        side="LONG",
        quantity=0.8,
        entryPrice=5238.4,
        markPrice=5271.8,
        pnl=26.72,
        openedAt=_NOW - timedelta(hours=3, minutes=20),
    ),
    OpenPosition(
        id="position-demo-2",
        symbol="EURUSD",
        side="SHORT",
        quantity=12000,
        entryPrice=1.0872,
        markPrice=1.0844,
        pnl=33.6,
        openedAt=_NOW - timedelta(hours=1, minutes=45),
    ),
]

# The metrics are filled in by get_strategies() from a run on the reference series.
_STRATEGIES = [
    TradingStrategy(
        id="trend-pullback",
        name="Trend Pullback",
        description="Illustrative pullback rules with a volatility filter.",
        status="PAPER",
        symbols=["SPX", "NVDA"],
        winRate=0,
        profitFactor=0,
        maxDrawdown=0,
        tradesCount=0,
    ),
    TradingStrategy(
        id="range-reversion",
        name="Range Reversion",
        description="Example mean-reversion rules for range-bound conditions.",
        status="RESEARCH",
        symbols=["EURUSD", "AAPL"],
        winRate=0,
        profitFactor=0,
        maxDrawdown=0,
        tradesCount=0,
    ),
    TradingStrategy(
        id="volatility-breakout",
        name="Volatility Breakout",
        description="A sample breakout hypothesis with a strict risk budget.",
        status="PAUSED",
        symbols=["BTCUSD", "SPX"],
        winRate=0,
        profitFactor=0,
        maxDrawdown=0,
        tradesCount=0,
    ),
]

_TRADES = [
    TradeRecord(
        id="demo-trade-001",
        symbol="SPX",
        side="LONG",
        quantity=0.5,
        entryPrice=5211.4,
        exitPrice=5230.2,
        pnl=9.4,
        openedAt=_NOW - timedelta(days=1, hours=3),
        closedAt=_NOW - timedelta(days=1, hours=1),
        result="WIN",
    ),
    TradeRecord(
        id="demo-trade-002",
        symbol="EURUSD",
        side="SHORT",
        quantity=8000,
        entryPrice=1.0901,
        exitPrice=1.0915,
        pnl=-11.2,
        openedAt=_NOW - timedelta(days=2, hours=5),
        closedAt=_NOW - timedelta(days=2, hours=2),
        result="LOSS",
    ),
    TradeRecord(
        id="demo-trade-003",
        symbol="NVDA",
        side="LONG",
        quantity=3,
        entryPrice=120.2,
        exitPrice=123.6,
        pnl=10.2,
        openedAt=_NOW - timedelta(days=3, hours=4),
        closedAt=_NOW - timedelta(days=3, hours=1),
        result="WIN",
    ),
    TradeRecord(
        id="demo-trade-004",
        symbol="BTCUSD",
        side="SHORT",
        quantity=0.02,
        entryPrice=68_200,
        exitPrice=67_940,
        pnl=5.2,
        openedAt=_NOW - timedelta(days=4, hours=6),
        closedAt=_NOW - timedelta(days=4, hours=4),
        result="WIN",
    ),
]


class DemoTradingService:
    """Deterministic demo responses; never accesses a broker or live data source."""

    def __init__(self) -> None:
        self._risk_settings = RiskSettings(
            riskPerTradePercent=0.5,
            dailyLossLimitPercent=2.0,
            maxDrawdownPercent=8.0,
            maxOpenPositions=4,
            executionEnabled=False,
        )

    def get_dashboard(self) -> DashboardSnapshot:
        balance = 100_000.0
        curve = [
            EquityPoint(
                timestamp=_NOW - timedelta(days=(29 - index)),
                value=balance + (index * 24.7) + (math.sin(index / 2.7) * 460),
            )
            for index in range(30)
        ]
        return DashboardSnapshot(
            updatedAt=_NOW,
            account=AccountSnapshot(
                currency="USD",
                balance=balance,
                equity=100_060.32,
                dayPnl=142.18,
                dayPnlPercent=0.14,
                openPositions=len(_POSITIONS),
                riskUsedPercent=31.5,
            ),
            equityCurve=curve,
            positions=_POSITIONS,
            signals=_SIGNALS,
        )

    def get_agents(self) -> list[TradingAgent]:
        return AGENTS

    def get_signals(self) -> list[TradingSignal]:
        return _SIGNALS

    def get_collaboration(self) -> list[AgentMessage]:
        return COLLABORATION

    def get_strategies(self) -> list[TradingStrategy]:
        candles = self._market_candles("SPY", "1M")
        catalogue = []
        for strategy in _STRATEGIES:
            outcome = simulate(strategy.id, candles, 100_000)
            profit = sum(t.pnl for t in outcome.trades if t.pnl > 0)
            loss = -sum(t.pnl for t in outcome.trades if t.pnl < 0)
            factor = min(profit / loss, 9.99) if loss else 9.99 if profit else 0.0
            catalogue.append(
                strategy.model_copy(
                    update={
                        "winRate": outcome.win_rate,
                        "profitFactor": round(factor, 2),
                        "maxDrawdown": outcome.max_drawdown_percent,
                        "tradesCount": outcome.trades_count,
                    }
                )
            )
        return catalogue

    def get_trades(self) -> list[TradeRecord]:
        return _TRADES

    def get_candles(self, symbol: str, count: int = 300) -> list[MarketCandle]:
        """Deterministic 15m OHLC series for the v2 pipeline (CandleSource port).

        The series switches between trending, ranging and volatile segments so every
        analytics module has something to react to. Same symbol and count, same prices.
        """
        instrument = _SYMBOLS.get(symbol.upper())
        if instrument is None:
            raise KeyError(symbol)
        _, base_price = instrument
        seed = f"{symbol.upper()}:15m".encode()
        rng = random.Random(int(hashlib.sha256(seed).hexdigest()[:8], 16))
        step = timedelta(minutes=15)
        end = _NOW.replace(second=0, microsecond=0) - timedelta(minutes=_NOW.minute % 15)
        drifts = (-0.0005, -0.0002, 0.0, 0.0, 0.0002, 0.0005)
        vols = (0.0007, 0.0012, 0.0012, 0.0025)
        current = base_price
        drift = vol = 0.0
        candles: list[MarketCandle] = []
        for index in range(count):
            if index % 40 == 0:
                drift = rng.choice(drifts)
                vol = rng.choice(vols)
            open_price = current
            close_price = max(base_price * 0.5, open_price * (1 + drift + rng.gauss(0, vol)))
            wick = abs(rng.gauss(0, vol)) * open_price
            high_price = max(open_price, close_price) + wick * rng.random()
            low_price = min(open_price, close_price) - wick * rng.random()
            candles.append(
                MarketCandle(
                    timestamp=end - step * (count - 1 - index),
                    open=round(open_price, 5),
                    high=round(high_price, 5),
                    low=round(low_price, 5),
                    close=round(close_price, 5),
                )
            )
            current = close_price
        return candles

    def get_account_state(self) -> AccountState:
        """AccountState port: a deterministic demo account (no broker behind it)."""
        return AccountState(
            currency="USD",
            equity=100_060.32,
            dayPnlPercent=0.14,
            openRiskPercent=round(len(_POSITIONS) * 0.25, 4),
            openPositions=len(_POSITIONS),
        )

    def _market_candles(self, symbol: str, interval: str) -> list[MarketCandle]:
        """Generated series behind the chart and the demo backtests. Same inputs, same prices."""
        _, base_price = _SYMBOLS[symbol.upper()]
        seed = f"{symbol.upper()}:{interval}".encode()
        rng = random.Random(int(hashlib.sha256(seed).hexdigest()[:8], 16))
        step = {"1D": timedelta(hours=1), "1W": timedelta(hours=4), "1M": timedelta(days=1)}[
            interval
        ]
        current = base_price
        candles: list[MarketCandle] = []
        for index in range(_SERIES_BARS):
            drift = math.sin(index / 4.0) * base_price * 0.0012
            movement = rng.uniform(-0.0018, 0.0018) * base_price
            open_price = current
            close_price = max(base_price * 0.75, open_price + drift + movement)
            high_price = max(open_price, close_price) + rng.uniform(0.0002, 0.0012) * base_price
            low_price = min(open_price, close_price) - rng.uniform(0.0002, 0.0012) * base_price
            candles.append(
                MarketCandle(
                    timestamp=_NOW - step * (_SERIES_BARS - 1 - index),
                    open=round(open_price, 5),
                    high=round(high_price, 5),
                    low=round(low_price, 5),
                    close=round(close_price, 5),
                )
            )
            current = close_price
        return candles

    def get_market(self, symbol: str, interval: str) -> MarketSnapshot:
        candles = self._market_candles(symbol, interval)
        series = build_series(candles)
        return MarketSnapshot(
            symbol=symbol.upper(),
            name=_SYMBOLS[symbol.upper()][0],
            interval=interval,
            candles=candles[-_CHART_BARS:],
            indicators=[
                MarketIndicator(name="EMA 20", value=round(series.ema_fast[-1], 5), unit="price"),
                MarketIndicator(name="EMA 50", value=round(series.ema_slow[-1], 5), unit="price"),
                MarketIndicator(name="RSI 14", value=round(series.rsi[-1], 1), unit="index"),
                MarketIndicator(name="ATR 14", value=round(series.atr[-1], 5), unit="price"),
            ],
        )

    def run_backtest(self, request: BacktestInput) -> BacktestResult:
        if request.strategyId not in STRATEGIES:
            raise KeyError(request.strategyId)
        candles = self._market_candles(request.symbol, request.interval)
        outcome = simulate(request.strategyId, candles, request.startingCapital)
        return BacktestResult(
            strategyId=request.strategyId,
            symbol=request.symbol.upper(),
            netReturnPercent=outcome.net_return_percent,
            winRate=outcome.win_rate,
            maxDrawdownPercent=outcome.max_drawdown_percent,
            tradesCount=outcome.trades_count,
            equityCurve=[
                EquityPoint(timestamp=timestamp, value=value)
                for timestamp, value in outcome.equity_curve
            ],
        )

    def get_risk_settings(self) -> RiskSettings:
        return self._risk_settings

    def update_risk_settings(self, settings: RiskSettingsInput) -> RiskSettings:
        self._risk_settings = RiskSettings(
            **settings.model_dump(),
            executionEnabled=False,
        )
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
                    name="PostgreSQL",
                    status="NOT_CONFIGURED",
                    note="A repository interface is scaffolded; demo records are in memory.",
                ),
                IntegrationStatus(
                    name="Analytics pipeline (v2)",
                    status="READY",
                    note="Deterministic analytics, rule engine and hard risk gate; no LLM.",
                ),
                IntegrationStatus(
                    name="LLM Critic",
                    status="READY" if app_settings.agents_enabled else "NOT_CONFIGURED",
                    note=(
                        f"Reviews entry candidates only, using {app_settings.critic_model}; "
                        "can lower confidence or veto."
                        if app_settings.agents_enabled
                        else "Off (AGENTS_ENABLED=false). No LLM calls at runtime."
                    ),
                ),
                IntegrationStatus(
                    name="Capital.com EUR/USD prices",
                    status=(
                        "READY"
                        if app_settings.market_data_source == "capital"
                        else "NOT_CONFIGURED"
                    ),
                    note=(
                        "Demo-account prices, read-only, used for EURUSD pipeline cycles."
                        if app_settings.market_data_source == "capital"
                        else "Off (MARKET_DATA_SOURCE=demo). All prices are simulated."
                    ),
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


class DemoSink:
    """ExecutionSink port for demo mode: records approved decisions in memory only.

    It never contacts a broker; MetaTrader 5 stays fail-closed in app/connectors/mt5.py.
    """

    def __init__(self) -> None:
        self.records: list[ExecutionReport] = []

    def submit(self, decision: Decision, verdict: Verdict, regime: RegimeMap) -> ExecutionReport:
        if not verdict.approved or decision.action == "HOLD":
            report = ExecutionReport(
                sink="demo", accepted=False, note="Not approved by RiskGate; nothing recorded."
            )
        else:
            report = ExecutionReport(
                sink="demo",
                accepted=True,
                orderId=f"demo-{decision.cycleId}",
                note=(
                    f"Simulated {decision.action} on {decision.symbol} at "
                    f"{verdict.finalSizePercent:.4f}% risk. No order was sent anywhere."
                ),
            )
        self.records.append(report)
        return report


demo_trading_service = DemoTradingService()
