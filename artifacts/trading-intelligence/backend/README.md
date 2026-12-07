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

## Project map

- `app/api/` — HTTP routes for dashboard, markets, agents, strategies, risk, and history
- `app/agents/` — agent roster, analysis pipeline (`pipeline.py`), and collaboration generated from pipeline verdicts
- `app/connectors/` — integration boundaries; MetaTrader 5 is deliberately unavailable
- `app/core/` — environment-backed settings and safe defaults
- `app/domain/` — response models and replaceable provider/repository interfaces
- `app/services/` — demo data, candle-derived indicators (`indicators.py`), and the simulated backtest implementation

## Analysis pipeline

Signals are not a hardcoded list. Each request runs `AnalysisPipeline` over the
generated candles: Market Analyst, Trend Hunter, Pattern Hunter and Volatility
Analyst produce weighted votes from EMA 20/50, RSI 14, ATR 14 and the last ten
candles. The Risk Manager gates the composite against `maxOpenPositions`,
exposure and the daily loss limit; the Critic measures disagreement and trims
confidence; the Master Agent aggregates. Agent statuses and the debate log are
built from the same verdicts. Results are cached per five-minute bucket, so
repeated calls inside a bucket are identical and the demo still advances.

## Backtest engine

`app/services/backtest.py` simulates each request bar by bar over the generated
candles (240 bars; the market endpoint returns the last 48 for the chart).
Entries and exits use EMA 20/50, RSI 14, ATR 14 and the prior ten-bar range:

- `trend-pullback` — buys the reclaim of EMA 20 inside an uptrend (mirror for
  shorts), 1.5 ATR stop, 3 ATR target, 12-bar time stop.
- `range-reversion` — fades moves 0.6 ATR away from a 20-period mean while RSI
  is stretched, 1.5 ATR stop and target.
- `volatility-breakout` — breaks of the prior ten-bar range, 2 ATR stop, 4 ATR
  target, 6-bar time stop.

Every fill pays a 2 bps fee and 1 bp of slippage against the position, 95% of
equity is allocated per trade, and the first 20 bars are warmup. Results report
net return from the mark-to-market equity curve, win rate, max drawdown from the
peak of that curve, and the number of closed trades. Outcomes are deterministic
for a given day and can be negative — no random or hashed values are used.

## Runtime boundaries

- Demo mode is required. Enabling order execution through an environment
  variable is rejected by settings validation.
- Risk settings are in-memory for this demo and reset when the service restarts.
- PostgreSQL, LangGraph, XGBoost, and PyTorch are optional future extensions;
  install the corresponding extras only when implementing those integrations.
- MetaTrader 5 is not imported or connected. Its connector fails closed until a
  separately reviewed integration is implemented.
- The API contains no order-placement endpoint.
