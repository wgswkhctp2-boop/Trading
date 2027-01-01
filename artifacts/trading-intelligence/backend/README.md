# AI Trading Intelligence API

This Python service powers the web app's demo workspace. Its market candles,
signals, account values, strategy results, and trade history are generated
examples. They are not live market data, investment advice, or real trades.
Two opt-in exceptions read real prices: EURUSD pipeline cycles and the paper trading script
(see below).

## Run locally

Whole app, from the repository root: `bash run-local.sh` (Linux, macOS or WSL).

API only, from this directory:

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

### Backtests in the web app

The Strategies screen runs `app/services/demo_backtest.py` bar by bar over the same 240 generated
candles the chart uses, with a 2 bps fee and 1 bp slippage per fill. Losses are shown as losses.
The prices are simulated, so the results say nothing about real markets; use the commands below.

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

### Trade audit

The app's Trade audit screen (`POST /api/trading/trade-audit`) takes a CSV of closed trades from
any bot and reports the result after costs and whether it can be told apart from luck.

- Columns: `opened_at, closed_at, side, quantity, entry_price, exit_price`, optional `symbol` and
  `fee` (total per trade). Common alternatives such as `qty` or `direction` also work.
- One unreadable row stops the audit: a skipped losing trade would change the answer.
- Trades of one day count as one observation. A verdict needs 30 trades on 10 days.
- The file is processed in memory and not stored. The report cannot show that trades are real.
- `python -m app.paper.run --trades-out trades.csv` writes the paper account in this format.
  The example on the screen is that bot on Gemini BTC/USD prices, December 2026, with a 0.02% fee.

### BTC signal studies

```sh
python -m app.research.signal_study   # the four 15m signals, 2022 onwards
python -m app.research.slow_trend     # slow daily trend rules against buy and hold
```

Both download BTC/USDT history from Binance's public archive into `data/binance/`. Neither found
an edge after costs; see `docs/research/2026-12-btc-signals.md` at the repository root.

### Pattern lab: one setup per strategy

```sh
python -m pip install -e '.[research]'
python -m app.research.lab list               # every strategy and its status
python -m app.research.lab run                # test them all on past prices
python -m app.research.lab run trend_both     # only one
```

Each strategy is a small file in `app/research/setups/`. To try an idea, copy a file, change it and
run it. The first run downloads about 48,000 small files from Binance's public archive
(about 10 minutes). The bar for a PASS rises with every setup added, because trying many ideas makes
a lucky winner likely. Do not delete failed setups: that would hide how many were tried.

Months after November 2026 appear in the last column as Binance publishes them. The first six setups
were written without seeing them, so leave those rules unchanged. Nothing here places orders.
Results: `docs/research/2027-01-pattern-lab.md` at the repository root.

### Agent pair: a Builder and a Reviewer

```sh
python -m app.research.agent_pair --ideas 2 --dry-run   # design and review only
python -m app.research.agent_pair --ideas 2             # also test and save
```

The Builder proposes new signals and strategies from the blocks in `lab.py` (return, volatility,
volume change, funding, distance from the high). The Reviewer approves, rejects or asks once for a
change, without seeing any result. Code then tests what was approved, fixes the cost, sets the
status and saves every tested setup, also the failures. The agents return data, never code.

Set `LLM_API_KEY` in a local `.env`. `LLM_BASE_URL`, `BUILDER_MODEL` and `REVIEWER_MODEL` choose the
service and models; the service must offer an OpenAI-compatible `/chat/completions` address. One
run makes 2 to 10 calls. The full conversation is kept in `research_logs/` (not committed).

A good result on past prices is weak evidence here: the models have read about those years. Judge a
setup by the "since then" column, which starts on the day it was created.

To put the paper account and the agents on one Google Cloud server, open Cloud Shell
(<https://shell.cloud.google.com>, also in a phone browser) and run:

```sh
curl -fsSL https://raw.githubusercontent.com/wgswkhctp2-boop/Trading/pattern-research/deploy/google-cloud.sh -o setup.sh && bash setup.sh
```

It asks before creating a server and asks for the AI key at the end, hidden. The key is saved only
on the server. There, `agents --ideas 2 --dry-run` runs the pair and `sudo agents-key` changes the
key. Strategies the agents save stay on the server until someone copies them to GitHub.

### Real EUR/USD prices from Capital.com (demo account)

1. Open a Capital.com demo account and turn on two-factor authentication.
2. In Settings > API integrations, generate a key and give it its own password.
3. Set these in a local `.env`, then restart the API:
   `MARKET_DATA_SOURCE=capital`, `CAPITAL_API_KEY`, `CAPITAL_IDENTIFIER` (your login) and
   `CAPITAL_API_PASSWORD` (the key's password, not the login password).
4. Check it: `python -m app.research.check_capital`

EURUSD cycles then carry `dataLabel: LIVE_PRICES`. Other symbols, the account and execution
stay simulated. If the source fails, the API answers 503 instead of using simulated prices.
When the market is closed the bars are STALE and the decision is HOLD.

### Paper trading (simulated account, 10,000 USD)

```sh
python -m app.paper.run                         # daily signals, live BTC/USD; Ctrl+C prints a summary
python -m app.research.daily_replay             # the same strategy on past prices (Binance)
python -m app.paper.run --strategy intraday --leverage 3
python -m app.paper.run --strategy intraday --csv data/BTCUSD.csv   # replay history
```

No key is needed and no order is sent anywhere. The API and the web app do not use it.

- **`daily` (default):** after each daily candle (00:00 UTC) four signals vote: price above the
  100-day average, 50-day over 200-day average, positive 90-day return, 55/20-day breakout. It
  buys on any day when at least 3 agree and sells when at most 1 is left. No short positions, no
  leverage, no target. A stop 20% below the entry covers a sudden crash; after a stop it waits
  for the next daily vote. The risk agent checks every entry with this account's own limits: 2%
  risk per trade, 4% daily loss and 15% drawdown. Each position is then about 10% of the
  account. On past prices it traded one or two times a year, with months in cash.
- **`intraday`:** the same analytics, engine and risk gate as the API on 15-minute bars. It showed
  no edge after costs (`docs/research/2026-12-btc-signals.md`).

- Buys fill at the ask, sells at the bid, plus 0.05% slippage and a 0.40% fee on each side
  (`--slippage`, `--fee`). The intraday stop, target and
  2-hour time exit match the backtest.
- The risk per trade (2% for `daily`, 0.5% for `intraday`) includes fees and slippage. A price gap past the stop can lose more.
- Leverage (1-5, isolated margin) only lowers the margin. An order whose liquidation price
  comes before its stop is refused.
- A price older than 10 seconds blocks entries, exits and every automatic fill. Gemini's
  timestamp is its response time, so this catches delayed data, not a market that stands still.
  The computer's clock must be right to within a few seconds.
- If a bar touches both the stop and the target, the stop counts.
- Exits are checked every 5 seconds while the script runs (`--poll-seconds`).
- Not modelled: funding and borrowing costs, order book depth, partial fills.
- The live account is saved in `data/paper/BTCUSD-daily.json` (`--state` for another file) after every
  trade, once a minute and on exit, and continues from there. Stops touched while the program was
  off are not seen; it warns about that and checks them from the current price on. A damaged file
  is refused, never replaced. To start over, move the file away. Replays are not saved.
- At the drawdown limit (15% below the highest equity, 8% for `intraday`) new trades stop. An account without open
  positions cannot recover by itself, so a person has to allow trading again: stop the program
  and run it once with `--reset-drawdown`. That measures the drawdown from today's equity and
  records the reset in the account file. Do not put this option in an automatic start command.
- `PaperBroker.submit_order` also supports limit orders; the strategy itself uses market orders.
- For fx files use `--calendar fx` and set `--spread` and `--fee` to your broker's values.
  Live EUR/USD needs a `QuoteProvider` for Capital.com, which does not exist yet.

### Paper account on a server

On a Debian 12+ or Ubuntu 24.04+ server with systemd, this installs the `daily` account as a
service that starts with the server and restarts after a crash:

```sh
sudo apt-get install -y git
git clone https://github.com/wgswkhctp2-boop/Trading
sudo bash Trading/deploy/install-paper-account.sh   # run again to update from GitHub

sudo journalctl -u paper-account -n 20              # what it is doing
sudo cat /var/lib/paper-account/BTCUSD-daily.json   # the account; back up this file
```

It asks for a price every 20 seconds and opens no port. After the drawdown limit, allow trading
again with:

```sh
sudo systemctl stop paper-account
cd /opt/trading/artifacts/trading-intelligence/backend
sudo -u paper /opt/paper-venv/bin/python -m app.paper.run \
  --state /var/lib/paper-account/BTCUSD-daily.json --reset-drawdown
sudo systemctl start paper-account
```

The critic, the `--compare-critic` run and the debate script call the Claude API: install
`.[critic]` and sign in with `ant auth login` (or set `ANTHROPIC_API_KEY`).

## Tests

```sh
python -m pip install -r requirements.txt pytest httpx
python -m pytest
```

## Project map

- `app/api/` — HTTP routes for dashboard, markets, agents, strategies, risk, history, trade audit and the v2 pipeline
- `app/analytics/` — deterministic features, trend, volatility, structure, patterns, context
- `app/decision/` — rule engine, hard risk gate, optional LLM critic
- `app/research/` — offline backtest and debate scripts
- `app/paper/` — simulated broker, replay and the paper trading script
- `app/data/` — CSV loader for historical candles (offline research and paper replay)
- `app/agents/` — roster shown in the UI (descriptive metadata only) and collaboration examples
- `app/connectors/` — read-only Capital.com demo and Gemini public prices; MetaTrader 5 is deliberately unavailable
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
  by the in-memory `DemoSink` only. `app/paper` fills them on a simulated account, outside the API.
- `AGENTS_ENABLED=false` (default): no LLM call happens at runtime.
- `DEBATE_OFFLINE=true` is required; the debate script is not reachable over HTTP.
