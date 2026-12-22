# AI Trading Intelligence API

This Python service powers the web app's demo workspace. Its market candles,
signals, account values, strategy results, and trade history are generated
examples. They are not live market data, investment advice, or real trades.
The one exception is opt-in: EURUSD pipeline cycles can read real prices (see below).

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

- `--cost`: spread + commission + slippage per round trip in price units (`0.0001` = 1 pip on
  EUR/USD). The default is 0, which makes results look better than they are; always set it.
  Position size is based on the stop distance alone, so a stopped trade loses 0.5% plus this cost.

### EUR/USD history from Dukascopy

Free, no account. Either export M15 candles with GMT time from
<https://www.dukascopy.com/swiss/english/marketwatch/historical/>, or in a shell with Node:

```sh
npx dukascopy-node -i eurusd -from 2024-01-01 -to 2025-01-01 -t m15 -f csv -dir data -fn EURUSD
python -m app.research.backtest --csv data/EURUSD.csv --cost 0.0001
```

Both formats state their own time zone, so `--tz-offset-hours` is ignored for them.
`data/` is not committed.

### Real EUR/USD prices from Capital.com (demo account)

1. Open a Capital.com demo account and turn on two-factor authentication.
2. In Settings > API integrations, generate a key and give it its own password.
3. Set these as secrets (Replit Secrets or a local `.env`), then restart the API:
   `MARKET_DATA_SOURCE=capital`, `CAPITAL_API_KEY`, `CAPITAL_IDENTIFIER` (your login) and
   `CAPITAL_API_PASSWORD` (the key's password, not the login password).
4. Check it: `python -m app.research.check_capital`

EURUSD cycles then carry `dataLabel: LIVE_PRICES`. Other symbols, the account and execution
stay simulated. If the source fails, the API answers 503 instead of using simulated prices.
When the market is closed the bars are STALE and the decision is HOLD.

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
- `app/connectors/` — read-only Capital.com demo prices; MetaTrader 5 is deliberately unavailable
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
