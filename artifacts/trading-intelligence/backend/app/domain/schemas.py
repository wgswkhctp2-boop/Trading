from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DemoMode = Literal["DEMO"]
DataLabel = Literal["SIMULATED"]
# Where a pipeline cycle's prices came from. The account and execution stay simulated either way.
PriceDataLabel = Literal["SIMULATED", "LIVE_PRICES"]
Interval = Literal["1D", "1W", "1M"]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccountSnapshot(ApiModel):
    currency: str
    balance: float
    equity: float
    dayPnl: float
    dayPnlPercent: float
    openPositions: int
    riskUsedPercent: float


class EquityPoint(ApiModel):
    timestamp: datetime
    value: float


class OpenPosition(ApiModel):
    id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    quantity: float
    entryPrice: float
    markPrice: float
    pnl: float
    openedAt: datetime


class TradingSignal(ApiModel):
    id: str
    symbol: str
    direction: Literal["LONG_BIAS", "SHORT_BIAS", "NEUTRAL"]
    timeframe: str
    confidence: float = Field(ge=0, le=100)
    rationale: str
    createdAt: datetime
    dataLabel: DataLabel = "SIMULATED"


class DashboardSnapshot(ApiModel):
    mode: DemoMode = "DEMO"
    dataLabel: DataLabel = "SIMULATED"
    updatedAt: datetime
    account: AccountSnapshot
    equityCurve: list[EquityPoint]
    positions: list[OpenPosition]
    signals: list[TradingSignal]


class TradingAgent(ApiModel):
    id: str
    name: str
    specialty: str
    status: Literal["ANALYZING", "MONITORING", "IDLE", "PAUSED"]
    confidence: float = Field(ge=0, le=100)
    summary: str
    lastRun: datetime


class MarketCandle(ApiModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float


class MarketIndicator(ApiModel):
    name: str
    value: float
    unit: str


class MarketSnapshot(ApiModel):
    symbol: str
    name: str
    interval: Interval
    dataLabel: DataLabel = "SIMULATED"
    candles: list[MarketCandle]
    indicators: list[MarketIndicator]


class TradingStrategy(ApiModel):
    id: str
    name: str
    description: str
    status: Literal["PAPER", "RESEARCH", "PAUSED"]
    symbols: list[str]
    winRate: float
    profitFactor: float
    maxDrawdown: float
    tradesCount: int


class BacktestInput(ApiModel):
    strategyId: str
    symbol: str
    interval: Interval
    startingCapital: float = Field(gt=0, le=1_000_000_000)


class BacktestResult(ApiModel):
    strategyId: str
    symbol: str
    dataLabel: DataLabel = "SIMULATED"
    netReturnPercent: float
    winRate: float
    maxDrawdownPercent: float
    tradesCount: int
    equityCurve: list[EquityPoint]


class AgentMessage(ApiModel):
    id: str
    agentId: str
    agentName: str
    message: str
    sentiment: Literal["SUPPORT", "CAUTION", "NEUTRAL"]
    createdAt: datetime


class TradeRecord(ApiModel):
    id: str
    symbol: str
    side: Literal["LONG", "SHORT"]
    quantity: float
    entryPrice: float
    exitPrice: float
    pnl: float
    openedAt: datetime
    closedAt: datetime
    result: Literal["WIN", "LOSS", "FLAT"]


class RiskSettingsInput(ApiModel):
    riskPerTradePercent: float = Field(gt=0, le=5)
    dailyLossLimitPercent: float = Field(gt=0, le=20)
    maxDrawdownPercent: float = Field(gt=0, le=50)
    maxOpenPositions: int = Field(ge=1, le=20)


class RiskSettings(RiskSettingsInput):
    executionEnabled: Literal[False] = False


class IntegrationStatus(ApiModel):
    name: str
    status: Literal["READY", "PLANNED", "NOT_CONFIGURED"]
    note: str


class SystemStatus(ApiModel):
    mode: DemoMode = "DEMO"
    dataLabel: DataLabel = "SIMULATED"
    tradingEnabled: Literal[False] = False
    integrations: list[IntegrationStatus]


class HealthStatus(ApiModel):
    status: Literal["ok"] = "ok"
    mode: DemoMode = "DEMO"
    dataLabel: DataLabel = "SIMULATED"


# --- Architecture v2: analytics -> decision -> risk gate contract -------------------------
# See docs/architecture-v2.md, section 5. Field names are camelCase like the rest of the API.

SignalDirection = Literal["LONG", "SHORT", "NEUTRAL"]
DataQuality = Literal["OK", "DEGRADED", "STALE"]
RegimeStructure = Literal["trend_up", "trend_down", "range", "expansion", "contraction"]
VolatilityRegime = Literal["low", "normal", "high", "extreme"]
Session = Literal["asia", "london", "new_york", "off_hours"]
DecisionAction = Literal["ENTER_LONG", "ENTER_SHORT", "HOLD"]
AnalyticsModuleId = Literal[
    "trend-hunter", "volatility-analyst", "pattern-hunter", "market-analyst"
]


class Invalidation(ApiModel):
    priceLevel: float | None = None
    condition: str = Field(min_length=1)


class Signal(ApiModel):
    agentId: AnalyticsModuleId
    cycleId: str
    symbol: str
    ts: datetime
    direction: SignalDirection
    # A ranking for now, not a calibrated probability.
    conviction: float = Field(ge=0, le=1)
    horizon: str
    regimeOk: bool
    evidence: list[str] = Field(min_length=1, max_length=5)
    invalidation: Invalidation
    dataQuality: DataQuality
    moduleVersion: str
    patternsDetected: list[str] = Field(default_factory=list)
    dataLabel: PriceDataLabel = "SIMULATED"


class RegimeMap(ApiModel):
    structure: RegimeStructure
    keyLevels: list[float]
    atrPct: float = Field(ge=0)
    session: Session


class VolatilityState(ApiModel):
    regime: VolatilityRegime
    expansion: bool
    bandWidthPct: float = Field(ge=0)
    # Informational: RiskGate recomputes the multiplier from `regime` and never trusts this field.
    sizeMultiplier: float = Field(ge=0.25, le=1.0)


class Decision(ApiModel):
    cycleId: str
    symbol: str
    action: DecisionAction
    confidence: float = Field(ge=0, le=1)
    citedSignals: list[AnalyticsModuleId]
    rationale: str
    requiresCritic: bool
    # Decision deliberately carries no position size; size is computed in RiskGate.


class CriticReview(ApiModel):
    verdict: Literal["PASS", "LOWER", "VETO"]
    confidenceBefore: float = Field(ge=0, le=1)
    confidenceAfter: float = Field(ge=0, le=1)
    note: str
    model: str


class AccountState(ApiModel):
    currency: str
    equity: float = Field(gt=0)
    # Realised P&L for the current trading day, as a percent of equity (negative = loss).
    dayPnlPercent: float
    # Worst-case loss of positions already open, as a percent of equity.
    openRiskPercent: float = Field(ge=0)
    openPositions: int = Field(ge=0)
    # Current drawdown from the account's equity peak, as a non-negative percent.
    drawdownPercent: float = Field(ge=0, default=0.0)


class Verdict(ApiModel):
    approved: bool
    # Percent of equity put at risk; 0..0.5.
    finalSizePercent: float = Field(ge=0, le=0.5)
    finalRiskAmount: float = Field(ge=0)
    sizeMultiplier: float = Field(ge=0, le=1.0)
    reasons: list[str]
    vetoReason: str | None = None


class PaperVerdict(Verdict):
    """For the mid-term paper account, which has higher limits. The API never returns it."""

    finalSizePercent: float = Field(ge=0, le=2)


class ExecutionReport(ApiModel):
    sink: Literal["demo", "paper"]
    accepted: bool
    orderId: str | None = None
    note: str
    dataLabel: DataLabel = "SIMULATED"


class PipelineRunInput(ApiModel):
    symbol: str = Field(min_length=1, max_length=16)


class PipelineRun(ApiModel):
    cycleId: str
    symbol: str
    interval: Literal["15m"] = "15m"
    ts: datetime
    mode: DemoMode = "DEMO"
    dataLabel: PriceDataLabel = "SIMULATED"
    signals: list[Signal]
    regime: RegimeMap
    volatility: VolatilityState
    decision: Decision
    critic: CriticReview | None = None
    verdict: Verdict
    execution: ExecutionReport | None = None


class AnalyticsReport(ApiModel):
    """Output of one analytics pass. Internal to the pipeline; not part of the HTTP contract."""

    cycleId: str
    symbol: str
    ts: datetime
    signals: list[Signal]
    regime: RegimeMap
    volatility: VolatilityState


class TradeAuditInput(ApiModel):
    # The text of the uploaded file. It is read in memory and never stored.
    csv: str = Field(min_length=1, max_length=2_000_000)
    startingBalance: float = Field(gt=0, le=1_000_000_000)
    # Used only for trades without a recorded fee.
    feePercentPerSide: float = Field(ge=0, le=5)


class AuditEquityPoint(ApiModel):
    timestamp: datetime
    beforeCosts: float
    afterCosts: float


class TradeAuditReport(ApiModel):
    verdict: Literal[
        "PROFIT_BEYOND_CHANCE", "NOT_DISTINGUISHABLE", "LOSS_BEYOND_CHANCE", "TOO_FEW_TRADES"
    ]
    tradesCount: int
    tradingDays: int
    firstTradeAt: datetime
    lastTradeAt: datetime
    grossPnl: float
    costs: float
    netPnl: float
    startingBalance: float
    finalBalance: float
    netReturnPercent: float
    winRate: float
    # None when no trade lost.
    profitFactor: float | None
    # From closed trades only.
    maxDrawdownPercent: float
    # Per trade, in basis points of position value (1 bps = 0.01%).
    averageGrossBps: float
    averageNetBps: float
    averageNetLowBps: float
    averageNetHighBps: float
    # How often chance alone gives an average at least this far from zero.
    chancePercent: float
    netPnlWithoutBestTrade: float
    # First entry price to last exit price; None for several or unnamed instruments.
    marketChangePercent: float | None
    warnings: list[str]
    equityCurve: list[AuditEquityPoint]
