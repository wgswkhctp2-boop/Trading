"""Offline walk-forward backtest of the v2 pipeline (architecture v2, sections 7–8).

Each 15m bar is one cycle: analytics on the bars up to and including it, the rule engine,
optionally the Critic, then the RiskGate. An approved entry fills at the next bar's open
with an ATR stop, a 2R target and a time exit. One position at a time.

    python -m app.research.backtest --symbol SPX --bars 1000
    AGENTS_ENABLED=true python -m app.research.backtest --symbol SPX --compare-critic

Not reachable over HTTP. Runs on the simulated demo series only.
"""

import argparse
import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field

from app.analytics import compute
from app.analytics.features import MIN_BARS
from app.core.settings import settings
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
BARS_PER_YEAR = BARS_PER_DAY * 365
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
    bars: int
    cycles: int
    holds: int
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
    holds = proposed = gate_vetoes = critic_vetoes = 0
    cycles = 0

    i = max(MIN_BARS, WINDOW) - 1
    while i < len(candles) - 1:
        bar_day = candles[i].timestamp.date()
        if bar_day != day:
            day, day_pnl = bar_day, 0.0
        cycles += 1
        window = candles[max(0, i - WINDOW + 1) : i + 1]
        cycle_id = f"{symbol}-bt-{i}"
        report = compute(window, symbol, cycle_id)
        account = AccountState(
            currency="USD",
            equity=equity,
            dayPnlPercent=day_pnl / equity * 100,
            openRiskPercent=0.0,
            openPositions=0,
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
        r_mult = move / stop_dist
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
    sharpe = mean / sd * math.sqrt(BARS_PER_YEAR) if sd > 0 else 0.0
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
        bars=len(candles),
        cycles=cycles,
        holds=holds,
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
        critic_calls=calls,
        critic_cost_usd=round(cost, 4),
        critic_cost_per_day_usd=round(cost / days, 4),
        trade_list=trades,
    )


def _summary(report: BacktestReport) -> dict:
    data = asdict(report)
    data.pop("trade_list")
    return data


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--symbol", default="SPX")
    parser.add_argument("--bars", type=int, default=1000)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--critic", action="store_true", help="run with the LLM Critic")
    group.add_argument(
        "--compare-critic", action="store_true", help="run code-only and code+Critic"
    )
    args = parser.parse_args(argv)

    candles = demo_trading_service.get_candles(args.symbol, args.bars)
    if (args.critic or args.compare_critic) and not settings.agents_enabled:
        parser.error("The Critic is an LLM call; set AGENTS_ENABLED=true to use it.")

    if args.compare_critic:
        base = run_backtest(candles, args.symbol.upper())
        with_critic = run_backtest(
            candles, args.symbol.upper(), critic=ClaudeCritic(settings.critic_model)
        )
        print(
            json.dumps(
                {"code_only": _summary(base), "code_plus_critic": _summary(with_critic)}, indent=2
            )
        )
        return
    critic = ClaudeCritic(settings.critic_model) if args.critic else None
    print(json.dumps(_summary(run_backtest(candles, args.symbol.upper(), critic)), indent=2))


if __name__ == "__main__":
    main()
