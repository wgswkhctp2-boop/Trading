# AI Trading Intelligence API

This Python service powers the web app's demo workspace. BTC/USD and ETH/USD
candles, indicators and bid/ask come from the public Revolut X API. All other
candles, signals, account values, strategy results, and trade history are generated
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

## Project map

- `app/api/` — HTTP routes for dashboard, markets, agents, strategies, risk, and history
- `app/agents/` — agent roster and collaboration examples
- `app/connectors/` — integration boundaries; Revolut X public market data; MetaTrader 5 is deliberately unavailable
- `app/core/` — environment-backed settings and safe defaults
- `app/domain/` — response models and replaceable provider/repository interfaces
- `app/services/` — demo data and the simulated backtest implementation

## Market data and costs

- `MARKET_DATA_PROVIDER=revolut_x` (default) needs no API key. Use `demo` to go
  back to generated prices.
- If Revolut X fails or returns bad or stale data, `/market` answers 503. It never
  substitutes simulated prices.
- Revolut X does not supply EUR/USD here; that symbol stays simulated.
- A 0% maker fee applies only to orders that rest on the book. Orders that take
  liquidity, such as a market stop loss, pay the taker fee and the spread.
  Backtests must also model limit orders that never fill.

Tests: `python -m pip install pytest httpx && python -m pytest`

## Runtime boundaries

- Demo mode is required. Enabling order execution through an environment
  variable is rejected by settings validation.
- Risk settings are in-memory for this demo and reset when the service restarts.
- PostgreSQL, LangGraph, XGBoost, and PyTorch are optional future extensions;
  install the corresponding extras only when implementing those integrations.
- MetaTrader 5 is not imported or connected. Its connector fails closed until a
  separately reviewed integration is implemented.
- The API contains no order-placement endpoint.
