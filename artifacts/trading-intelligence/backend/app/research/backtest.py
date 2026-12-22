"""Offline walk-forward backtest of the v2 pipeline (architecture v2, sections 7–8).

Each 15m bar is one cycle: analytics on the bars up to and including it, the rule engine,
optionally the Critic, then the RiskGate. An approved entry fills at the next bar's open
with an ATR stop, a 2R target and a time exit. One position at a time.

    python -m app.research.backtest --symbol SPX --bars 1000
    python -m app.research.backtest --csv data/EURUSD.csv --tz-offset-hours 2 \
        --start 2023-01-01 --end 2024-01-01
    AGENTS_ENABLED=true python -m app.research.backtest --symbol SPX --compare-critic

Not reachable over HTTP. Runs on the simulated demo series, or on historical 15m candles
loaded from a CSV file (see app/data/csv_candles.py for the accepted layouts).
"""

import argparse
import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.analytics import compute
from app.analytics.context import MarketCalendar
from app.analytics.features import MIN_BARS
from app.core.settings import settings
from app.data.csv_candles import CsvFormatError, load_csv
from app.decision.engine import ENTRY_THRESHOLD, RuleDecisionEngine
from app.decision.llm_critic import ClaudeCritic, apply_review
from app.decision.risk_gate import HardRiskGate
from app.domain.ports import Critic
from app.domain.schemas import AccountState, MarketCandle, RiskSettings
from app.services.demo_trading import demo_trading_service

WINDOW = 200
STOP_ATR = 1.5
TARGET_R = 2.0
MAX_HOLD_BARS = 8  # 2 hours of 15m bars
BARS_PER_DAY = 96
# Trading days per year, for annualising the Sharpe ratio.
TRADING_DAYS: dict[str, int] = {"24x7": 365, "fx": 260}
STARTING_EQUITY = 100_000.0
# Claude Haiku 5.5 list price, USD per million tokens (input, output). Used for estimates only.
CRITIC_PRICE_PER_MTOK = (0.10, 0.50)


@dataclass
class Trade:
    entry_index: int
    exit_index: int
    side: str
    entry: float
    exit: float
    risk_pct: float
    r_multiple: float
    exit_reason: str


@dataclass
class BacktestReport:
    symbol: str
    data_source: str
    first_bar: str | None
    last_bar: str | None
    bars: int
    cycles: int
    holds: int
    # Cycles where data quality forced HOLD (gaps, too little history). High = check the data.
    degraded_cycles: int
    entries_proposed: int
    vetoed_by_gate: int
    vetoed_by_critic: int
    trades: int
    win_rate: float
    avg_r: float
    net_return_pct: float
    max_drawdown_pct: float
    sharpe: float
    benchmark_return_pct: float
    decision_log_sha256: str
    # Spread + commission + slippage per round trip, in price units. 0 = costs ignored.
    cost_per_trade: float = 0.0
    critic_calls: int = 0
    critic_cost_usd: float = 0.0
    critic_cost_per_day_usd: float = 0.0
    trade_list: list[Trade] = field(default_factory=list)


def _simulate_exit(
    candles: Sequence[MarketCandle], start: int, side: str, entry: float, stop: float, target: float
) -> tuple[int, float, str]:
    last = min(len(candles) - 1, start + MAX_HOLD_BARS - 1)
    for i in range(start, last + 1):
        bar = candles[i]
        if side == "LONG":
            if bar.low <= stop:  # stop checked first: the conservative assumption
                return i, stop, "stop"
            if bar.high >= target:
                return i, target, "target"
        else:
            if bar.high >= stop:
                return i, stop, "stop"
            if bar.low <= target:
                return i, target, "target"
    return last, candles[last].close, "time"


def run_backtest(
    candles: Sequence[MarketCandle],
    symbol: str,
    critic: Critic | None = None,
    risk_settings: RiskSettings | None = None,
    calendar: MarketCalendar = "24x7",
    data_source: str = "demo (SIMULATED)",
    trade_cost: float = 0.0,
) -> BacktestReport:
    engine = RuleDecisionEngine()
    gate = HardRiskGate()
    risk = risk_settings or demo_trading_service.get_risk_settings()

    equity = STARTING_EQUITY
    peak = equity
    max_dd = 0.0
    day = None
    day_pnl = 0.0
    equity_curve = [equity]
    log: list[dict] = []
    trades: list[Trade] = []
    holds = proposed = gate_vetoes = critic_vetoes = degraded = 0
    cycles = 0

    i = max(MIN_BARS, WINDOW) - 1
    while i < len(candles) - 1:
        bar_day = candles[i].timestamp.date()
        if bar_day != day:
            day, day_pnl = bar_day, 0.0
        cycles += 1
        window = candles[max(0, i - WINDOW + 1) : i + 1]
        cycle_id = f"{symbol}-bt-{i}"
        report = compute(window, symbol, cycle_id, calendar=calendar)
        if any(s.dataQuality != "OK" for s in report.signals):
            degraded += 1
        peak = max(peak, equity)
        account = AccountState(
            currency="USD",
            equity=equity,
            dayPnlPercent=day_pnl / equity * 100,
            openRiskPercent=0.0,
            openPositions=0,
            drawdownPercent=(peak - equity) / peak * 100,
        )
        decision = engine.decide(report.signals, report.regime, report.volatility, account)
        critic_verdict = None
        if decision.action != "HOLD":
            proposed += 1
            if critic is not None:
                review = critic.review(decision, report)
                critic_verdict = review.verdict
                decision = apply_review(decision, review, ENTRY_THRESHOLD)
                if decision.action == "HOLD":
                    critic_vetoes += 1
        verdict = gate.check(decision, report.volatility, account, risk)
        log.append(
            {
                "i": i,
                "action": decision.action,
                "confidence": decision.confidence,
                "critic": critic_verdict,
                "approved": verdict.approved,
                "size": verdict.finalSizePercent,
            }
        )
        if decision.action == "HOLD":
            holds += 1
            i += 1
            equity_curve.append(equity)
            continue
        if not verdict.approved:
            gate_vetoes += 1
            i += 1
            equity_curve.append(equity)
            continue

        side = "LONG" if decision.action == "ENTER_LONG" else "SHORT"
        entry = candles[i + 1].open
        atr_abs = report.regime.atrPct / 100 * candles[i].close
        stop_dist = max(atr_abs * STOP_ATR, entry * 1e-5)
        stop = entry - stop_dist if side == "LONG" else entry + stop_dist
        target = entry + TARGET_R * stop_dist if side == "LONG" else entry - TARGET_R * stop_dist
        exit_i, exit_px, reason = _simulate_exit(candles, i + 1, side, entry, stop, target)
        move = (exit_px - entry) if side == "LONG" else (entry - exit_px)
        r_mult = (move - trade_cost) / stop_dist
        pnl = equity * verdict.finalSizePercent / 100 * r_mult
        equity += pnl
        day_pnl += pnl
        trades.append(
            Trade(i + 1, exit_i, side, entry, exit_px, verdict.finalSizePercent, r_mult, reason)
        )
        equity_curve.extend([equity] * (exit_i - i))
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak * 100)
        i = exit_i + 1

    returns = [(b - a) / a for a, b in zip(equity_curve, equity_curve[1:], strict=False) if a > 0]
    mean = sum(returns) / len(returns) if returns else 0.0
    sd = math.sqrt(sum((r - mean) ** 2 for r in returns) / len(returns)) if returns else 0.0
    bars_per_year = BARS_PER_DAY * TRADING_DAYS[calendar]
    sharpe = mean / sd * math.sqrt(bars_per_year) if sd > 0 else 0.0
    start_px = candles[max(MIN_BARS, WINDOW) - 1].close
    benchmark = (candles[-1].close - start_px) / start_px * 100
    wins = sum(1 for t in trades if t.r_multiple > 0)
    digest = hashlib.sha256(json.dumps(log, sort_keys=True).encode()).hexdigest()

    calls = getattr(critic, "calls", 0)
    cost = 0.0
    if critic is not None:
        cost = (
            getattr(critic, "input_tokens", 0) * CRITIC_PRICE_PER_MTOK[0]
            + getattr(critic, "output_tokens", 0) * CRITIC_PRICE_PER_MTOK[1]
        ) / 1_000_000
    days = max(1.0, cycles / BARS_PER_DAY)
    return BacktestReport(
        symbol=symbol,
        data_source=data_source,
        first_bar=candles[0].timestamp.isoformat() if candles else None,
        last_bar=candles[-1].timestamp.isoformat() if candles else None,
        bars=len(candles),
        cycles=cycles,
        holds=holds,
        degraded_cycles=degraded,
        entries_proposed=proposed,
        vetoed_by_gate=gate_vetoes,
        vetoed_by_critic=critic_vetoes,
        trades=len(trades),
        win_rate=round(wins / len(trades) * 100, 2) if trades else 0.0,
        avg_r=round(sum(t.r_multiple for t in trades) / len(trades), 3) if trades else 0.0,
        net_return_pct=round((equity - STARTING_EQUITY) / STARTING_EQUITY * 100, 3),
        max_drawdown_pct=round(max_dd, 3),
        sharpe=round(sharpe, 3),
        benchmark_return_pct=round(benchmark, 3),
        decision_log_sha256=digest,
        cost_per_trade=trade_cost,
        critic_calls=calls,
        critic_cost_usd=round(cost, 4),
        critic_cost_per_day_usd=round(cost / days, 4),
        trade_list=trades,
    )


def _summary(report: BacktestReport) -> dict:
    data = asdict(report)
    data.pop("trade_list")
    return data


def _date(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--symbol", default=None, help="demo symbol, or a label for --csv")
    parser.add_argument("--bars", type=int, default=1000, help="demo series length")
    parser.add_argument("--csv", help="historical 15m (or finer) OHLC CSV file")
    parser.add_argument(
        "--tz-offset-hours",
        type=float,
        default=0.0,
        help="broker server time offset from UTC in the CSV, e.g. 2 for UTC+2",
    )
    parser.add_argument(
        "--calendar",
        choices=["24x7", "fx"],
        default=None,
        help="market closures to tolerate (default: fx with --csv, 24x7 for demo data)",
    )
    parser.add_argument("--start", type=_date, help="first day to include, YYYY-MM-DD (UTC)")
    parser.add_argument("--end", type=_date, help="first day to exclude, YYYY-MM-DD (UTC)")
    parser.add_argument(
        "--cost",
        type=float,
        default=0.0,
        help="round-trip cost (spread, commission, slippage) in price units: 0.0001 = 1 pip",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--critic", action="store_true", help="run with the LLM Critic")
    group.add_argument(
        "--compare-critic", action="store_true", help="run code-only and code+Critic"
    )
    args = parser.parse_args(argv)

    if not 0 <= args.cost < float("inf"):
        parser.error("--cost must be zero or more.")
    if (args.critic or args.compare_critic) and not settings.agents_enabled:
        parser.error("The Critic is an LLM call; set AGENTS_ENABLED=true to use it.")

    if args.csv:
        symbol = (args.symbol or Path(args.csv).stem).upper()
        calendar = args.calendar or "fx"
        try:
            candles, load = load_csv(args.csv, args.tz_offset_hours, args.start, args.end)
        except (OSError, CsvFormatError) as error:
            parser.error(str(error))
        source = f"csv:{args.csv} (HISTORICAL)"
        loaded = load.summary()
    else:
        symbol = (args.symbol or "SPX").upper()
        calendar = args.calendar or "24x7"
        candles = demo_trading_service.get_candles(symbol, args.bars)
        source = "demo (SIMULATED)"
        loaded = None
    if len(candles) < max(MIN_BARS, WINDOW) + 1:
        parser.error(f"Only {len(candles)} bars after loading; need more than {WINDOW}.")

    def run(critic: Critic | None) -> dict:
        return _summary(
            run_backtest(
                candles, symbol, critic, calendar=calendar, data_source=source, trade_cost=args.cost
            )
        )

    if args.compare_critic:
        result = {
            "code_only": run(None),
            "code_plus_critic": run(ClaudeCritic(settings.critic_model)),
        }
    else:
        result = run(ClaudeCritic(settings.critic_model) if args.critic else None)
    if loaded is not None:
        result = {"load": loaded, "backtest": result}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
