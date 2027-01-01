"""The v2 pipeline on the paper account: sizing with costs, time exits, replay, live loop."""

import json
import math
from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.domain.ports import MarketDataUnavailable
from app.domain.schemas import Decision, RegimeMap, Verdict
from app.paper import run
from app.paper.broker import PaperBroker
from app.paper.models import ExitReason, Side
from app.paper.replay import ReplayProvider
from app.paper.session import PaperSink, build_paper_pipeline, close_expired
from app.services.demo_trading import demo_trading_service
from tests.conftest import make_candles

S = "BTCUSD"
REGIME = RegimeMap(structure="trend_up", keyLevels=[], atrPct=0.4, session="london")
OK = Verdict(
    approved=True, finalSizePercent=0.5, finalRiskAmount=50.0, sizeMultiplier=1.0, reasons=[]
)


def decision(action="ENTER_LONG"):
    return Decision(
        cycleId="c1",
        symbol=S,
        action=action,
        confidence=0.6,
        citedSignals=["trend-hunter"],
        rationale="r",
        requiresCritic=True,
    )


def started(closes, **kwargs):
    provider = ReplayProvider(S, make_candles(closes), **kwargs)
    provider.advance()
    return provider, PaperBroker(provider, clock=provider.now)


@pytest.mark.parametrize("leverage", [1, 5])
@pytest.mark.parametrize("action,crash", [("ENTER_LONG", 99.0), ("ENTER_SHORT", 101.0)])
def test_stopped_trade_loses_the_approved_amount_including_costs(action, crash, leverage):
    provider, broker = started([100.0, crash])
    report = PaperSink(broker, D(leverage)).submit(decision(action), OK, REGIME)
    assert report.accepted and report.sink == "paper"
    provider.advance()
    broker.process_bar(S, provider.current_bar(S))
    position = broker.positions[0]
    assert position.exit_reason is ExitReason.STOP_LOSS
    assert -50 <= position.net_pnl <= D("-49.98")  # rounded down to whole quantity steps


def test_sink_opens_nothing_when_not_approved_or_already_in_a_position():
    _, broker = started([100.0])
    sink = PaperSink(broker)
    veto = OK.model_copy(update={"approved": False})
    assert not sink.submit(decision(), veto, REGIME).accepted
    assert not sink.submit(decision("HOLD"), OK, REGIME).accepted
    assert not sink.submit(decision(), OK, REGIME.model_copy(update={"atrPct": 0.0})).accepted
    assert not broker.positions
    assert sink.submit(decision(), OK, REGIME).accepted
    assert not sink.submit(decision("ENTER_SHORT"), OK, REGIME).accepted
    assert len(broker.positions) == 1


def test_time_exit_after_two_hours():
    provider, broker = started([100.0] * 10)
    broker.submit_order(S, Side.BUY, D(1), D(90))
    for _ in range(7):
        provider.advance()
        close_expired(broker, provider.now())
    assert broker.open_positions
    provider.advance()
    close_expired(broker, provider.now())
    assert broker.positions[0].exit_reason is ExitReason.TIME


def test_replay_shows_only_closed_candles():
    provider = ReplayProvider(S, make_candles([100.0, 101.0, 102.0]), D("0.02"))
    with pytest.raises(MarketDataUnavailable):
        provider.get_quote(S)
    assert provider.get_candles(S, 5) == []
    assert provider.advance()
    assert len(provider.get_candles(S, 5)) == 1
    quote = provider.get_quote(S)
    assert (quote.bid, quote.ask) == (99, 101) and quote.time == provider.now()
    assert provider.advance() and provider.advance() and not provider.advance()
    with pytest.raises(KeyError):
        provider.get_quote("EURUSD")
    with pytest.raises(ValueError):
        ReplayProvider(S, list(reversed(make_candles([1.0, 2.0]))))


def trending(n=500):
    return [100 * (1 + 0.0008 * i + 0.004 * math.sin(i / 9)) for i in range(n)]


def test_csv_replay_trades_and_respects_limits(tmp_path, capsys):
    path = tmp_path / "BTCUSD.csv"
    rows = [
        f"{c.timestamp.isoformat()},{c.open},{c.high},{c.low},{c.close}"
        for c in make_candles(trending())
    ]
    path.write_text("\n".join(["timestamp,open,high,low,close", *rows]))
    run.main(["--strategy", "intraday", "--csv", str(path)])
    result = json.loads(capsys.readouterr().out)
    assert result["trades"] > 0 and result["fees"] > 0
    assert min(t["net_pnl"] for t in result["trade_list"] if t["net_pnl"]) >= -51
    run.main(["--strategy", "intraday", "--csv", str(path)])
    assert json.loads(capsys.readouterr().out) == result  # repeatable


def test_bad_arguments_are_refused(tmp_path):
    for argv in (
        ["--symbol", "EURUSD"],
        ["--leverage", "6"],
        ["--strategy", "intraday", "--csv", str(tmp_path / "none.csv")],
        ["--fee", "x"],
        ["--poll-seconds", "0"],
    ):
        with pytest.raises(SystemExit):
            run.main(argv)


def test_live_loop_runs_one_cycle_per_new_bar_and_survives_outages(monkeypatch):
    provider = ReplayProvider(S, make_candles(trending(400)))
    for _ in range(300):
        provider.advance()
    broker = PaperBroker(provider, clock=provider.now)
    pipeline = build_paper_pipeline(
        provider, broker, demo_trading_service.get_risk_settings, clock=provider.now
    )
    cycles = []
    original = pipeline.run
    monkeypatch.setattr(pipeline, "run", lambda s: cycles.append(s) or original(s))
    session = run.LiveSession(S, provider, broker, pipeline, clock=provider.now)
    session.step()
    session.step()
    assert cycles == []  # waits for the next bar
    provider.advance()

    def down(symbol):
        raise MarketDataUnavailable("down")

    with monkeypatch.context() as outage:
        outage.setattr(provider, "get_quote", down)
        session.step()
    assert cycles == []
    session.step()
    session.step()
    assert cycles == [S]


def test_stale_time_exit_is_retried(monkeypatch):
    provider, broker = started([100.0] * 12)
    broker.submit_order(S, Side.BUY, D(1), D(90))
    late = provider.now() + timedelta(hours=3)
    monkeypatch.setattr(broker, "_clock", lambda: late)
    close_expired(broker, late)
    assert broker.open_positions
