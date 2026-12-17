# AI Trading Intelligence API

This Python service powers the web app's demo workspace. Its market candles,
signals, account values, strategy results, and trade history are generated
examples. They are not live market data, investment advice, or real trades.

## Run locally

From this directory:

```sh
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Copy `.env.example` to `.env` only if you need to change local demo settings.
The API listens under `/api/trading`; interactive API documentation is at
`/api/trading/docs`.

## Architecture v2

The decision path is code, not LLM calls. See `docs/architecture-v2.md` at the repository root.

```
15m candles -> analytics (4 Signals + RegimeMap + VolatilityState)      app/analytics/
            -> rule DecisionEngine -> ENTER_LONG | ENTER_SHORT | HOLD    app/decision/engine.py
            -> [LLM critic: only if AGENTS_ENABLED=true, only on entry]  app/decision/llm_critic.py
            -> hard RiskGate (0.5% per trade, 2% per day, veto)         app/decision/risk_gate.py
            -> DemoSink (in-memory record; no broker)                    app/services/demo_trading.py
```

`POST /api/trading/pipeline/run` with `{"symbol": "SPX"}` runs one cycle on simulated data.

Offline research tools (never imported by the API):

```sh
python -m app.research.backtest --symbol SPX --bars 1000
AGENTS_ENABLED=true python -m app.research.backtest --symbol SPX --compare-critic
python -m app.research.debate --symbols SPX NVDA --out research_logs/debate.jsonl
```

### Backtesting on historical data

Export M15 (or M1/M5) bars from MetaTrader 5 — in the Symbols window choose the symbol,
open the Bars tab, request the date range and press Export — then run:

```sh
python -m app.research.backtest --csv data/EURUSD.csv --tz-offset-hours 2 \
    --start 2023-01-01 --end 2025-01-01
```

- `--tz-offset-hours`: the broker's server-time offset from UTC (often 2 or 3; check the
  time shown in Market Watch against UTC). Sessions are classified in UTC.
- `--calendar fx` (the default for CSV) treats the weekend close and Christmas / New Year as
  normal closures; any other missing bars still mark the data DEGRADED and force HOLD.
  Use `--calendar 24x7` for crypto.
- MT5 tab-separated exports, MT4-style headerless CSVs and generic
  `timestamp,open,high,low,close` files are accepted, in UTF-8 or UTF-16. Invalid rows are
  dropped and counted in the `load` section of the output; nothing is filled in.
- Check `degraded_cycles` in the result: a high count means gaps in the data, not a quiet market.

The critic, the `--compare-critic` run and the debate script call the Claude API: install
`.[critic]` and sign in with `ant auth login` (or set `ANTHROPIC_API_KEY`).

## Tests

```sh
python -m pip install -r requirements.txt pytest httpx
python -m pytest
```

## Project map

- `app/api/` — HTTP routes for dashboard, markets, agents, strategies, risk, history and the v2 pipeline
- `app/analytics/` — deterministic features, trend, volatility, structure, patterns, context
- `app/decision/` — rule engine, hard risk gate, optional LLM critic
- `app/research/` — offline backtest and debate scripts
- `app/data/` — CSV loader for historical candles (offline research only)
- `app/agents/` — roster shown in the UI (descriptive metadata only) and collaboration examples
- `app/connectors/` — integration boundaries; MetaTrader 5 is deliberately unavailable
- `app/core/` — environment-backed settings and safe defaults
- `app/domain/` — response models and replaceable provider/repository interfaces
- `app/services/` — demo data, demo port implementations and the pipeline wiring

## Runtime boundaries

- Demo mode is required. Enabling order execution through an environment
  variable is rejected by settings validation.
- Risk settings are in-memory for this demo and reset when the service restarts.
- PostgreSQL, LangGraph, XGBoost, and PyTorch are optional future extensions;
  install the corresponding extras only when implementing those integrations.
- MetaTrader 5 is not imported or connected. Its connector fails closed until a
  separately reviewed integration is implemented.
- The API contains no order-placement endpoint. Approved pipeline decisions are recorded
  by the in-memory `DemoSink` only.
- `AGENTS_ENABLED=false` (default): no LLM call happens at runtime.
- `DEBATE_OFFLINE=true` is required; the debate script is not reachable over HTTP.
