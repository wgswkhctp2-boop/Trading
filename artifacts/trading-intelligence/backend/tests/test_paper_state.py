"""The live paper account: saving, restarting, and the drawdown stop."""

import json
import os
import signal
from datetime import timedelta
from decimal import Decimal as D

import pytest

from app.decision.risk_gate import HardRiskGate
from app.domain.schemas import VolatilityState
from app.paper import run
from app.paper.models import BrokerConfig, ExitReason, OrderType, Side
from app.paper.state import AccountFile, StateError
from app.services.demo_trading import demo_trading_service
from tests.test_paper_broker import NO_COST, T0, FakeProvider, S, q
from tests.test_paper_session import decision

CONFIG = BrokerConfig()


def open_account(tmp_path, provider=None, config=CONFIG, now=T0, symbol=S, strategy="trend"):
    """The broker and its file, as after a program start (the lock is already released)."""
    account = AccountFile(tmp_path / "a.json", symbol, strategy, lambda: now)
    with account:
        return account.open(provider or FakeProvider(q(100)), config), account


def lose(broker, provider, percent):
    """Open 1x long with the whole account at 100 and close it ``percent`` lower."""
    quantity = broker.balance / 100
    broker.submit_order(S, Side.BUY, quantity, D(1))
    provider.quote = q(100 - percent)
    broker.close_position(len(broker.positions))
    provider.quote = q(100)


def gate(broker):
    return HardRiskGate().check(
        decision(),
        VolatilityState(regime="normal", expansion=False, bandWidthPct=1, sizeMultiplier=1),
        broker.get_account_state(),
        demo_trading_service.get_risk_settings(),
    )


def test_account_is_the_same_after_a_restart(tmp_path):
    provider = FakeProvider(q(100))
    broker, account = open_account(tmp_path, provider)
    broker.submit_order(S, Side.BUY, D("1.23456"), D(90), take_profit=D(120))
    broker.submit_order(S, Side.BUY, D(2), D(80), order_type=OrderType.LIMIT, limit_price=D(95))
    provider.quote = q(107)
    broker.poll(S)
    broker.submit_order(S, Side.SELL, D(1), D(130))
    broker.close_position(2)
    account.save(broker)

    again, _ = open_account(tmp_path, provider)
    assert again.positions == broker.positions and again.orders == broker.orders
    assert isinstance(again.positions[0].quantity, D) and again.positions[0].side is Side.BUY
    assert again.get_account_state() == broker.get_account_state()
    assert again.available_balance == broker.available_balance
    provider.quote = q(85)  # the restored stop still works
    again.poll(S)
    assert again.positions[0].exit_reason is ExitReason.STOP_LOSS


def test_todays_loss_still_counts_after_a_restart(tmp_path):
    provider = FakeProvider(q(100))
    broker, account = open_account(tmp_path, provider, NO_COST)
    lose(broker, provider, 3)
    account.save(broker)
    again, _ = open_account(tmp_path, provider, NO_COST)
    assert "Daily loss limit" in gate(again).vetoReason


def test_drawdown_stops_trading_until_a_person_resets_it(tmp_path):
    provider = FakeProvider(q(100))
    broker, account = open_account(tmp_path, provider, NO_COST)
    lose(broker, provider, 9)
    account.save(broker)
    later = T0 + timedelta(days=30)
    again, account = open_account(tmp_path, FakeProvider(q(100, time=later)), NO_COST, later)
    assert "Drawdown" in gate(again).vetoReason  # waiting and restarting do not help
    run.reset_drawdown(again, account, 8)
    last, _ = open_account(tmp_path, FakeProvider(q(100, time=later)), NO_COST, later)
    assert gate(last).approved
    assert last.balance == 9100  # the loss itself stays
    assert [(x.old_peak, x.equity) for x in last.drawdown_resets] == [(10000, 9100)]


def test_reset_is_refused_when_not_needed_or_with_an_open_position(tmp_path):
    provider = FakeProvider(q(100))
    broker, account = open_account(tmp_path, provider, NO_COST)
    with pytest.raises(StateError, match="nothing to reset"):
        run.reset_drawdown(broker, account, 8)
    broker.submit_order(S, Side.BUY, D(100), D(1))
    provider.quote = q(80)
    broker.poll(S)
    with pytest.raises(StateError, match="close every position"):
        run.reset_drawdown(broker, account, 8)
    assert broker.peak_equity == 10000


@pytest.mark.parametrize(
    "change,message",
    [
        (lambda d: d.update(balance="12000"), "does not match"),
        (lambda d: d.pop("positions"), "damaged"),
        (lambda d: d.update(version=2), "another version"),
        (lambda d: d.update(symbol="ETHUSD"), "ETHUSD account"),
        (lambda d: d.update(strategy="intraday"), "intraday strategy"),
        (lambda d: d.update(last_quotes={}), "last price"),
        (lambda d: d.update(fee_rate="0"), "fee_rate"),
    ],
)
def test_a_bad_file_is_refused_and_left_alone(tmp_path, change, message):
    broker, account = open_account(tmp_path)
    broker.submit_order(S, Side.BUY, D(1), D(90))
    account.save(broker)
    data = json.loads(account.path.read_text())
    change(data)
    account.path.write_text(json.dumps(data))
    before = account.path.read_bytes()
    with pytest.raises(StateError, match=message):
        open_account(tmp_path)
    assert account.path.read_bytes() == before


def test_empty_file_is_not_a_new_account(tmp_path):
    (tmp_path / "a.json").write_text("")
    with pytest.raises(StateError, match="damaged"):
        open_account(tmp_path)


def test_two_programs_cannot_use_one_account(tmp_path):
    with AccountFile(tmp_path / "a.json", S, "trend"):
        with pytest.raises(StateError, match="another program"):
            open_account(tmp_path)
    open_account(tmp_path)


def test_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    broker, account = open_account(tmp_path)
    before = account.path.read_bytes()
    broker.submit_order(S, Side.BUY, D(1), D(90))

    def full_disk(_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", full_disk)
    with pytest.raises(OSError):
        account.save_if_needed(broker)
    assert account.path.read_bytes() == before


def test_a_trade_is_saved_at_once_and_quiet_steps_are_not(tmp_path):
    broker, account = open_account(tmp_path)
    before = account.path.read_bytes()
    account.save_if_needed(broker)
    assert account.path.read_bytes() == before
    broker.submit_order(S, Side.BUY, D(1), D(90))
    account.save_if_needed(broker)
    assert len(open_account(tmp_path)[0].positions) == 1


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_a_stop_signal_finishes_the_step_and_saves(tmp_path, number):
    broker, account = open_account(tmp_path)
    steps = []

    class Session:
        symbol = S

        def step(self):
            os.kill(os.getpid(), number)
            broker.submit_order(S, Side.BUY, D(1), D(90))
            steps.append(1)

    handlers = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    run.trade_live(Session(), broker, account, 30, demo_trading_service.get_risk_settings)
    assert steps == [1]
    assert len(open_account(tmp_path)[0].positions) == 1
    assert handlers == (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))


def test_state_options_are_not_for_replays(capsys):
    with pytest.raises(SystemExit):
        run.main(["--strategy", "intraday", "--csv", "x.csv", "--reset-drawdown"])
    assert "not for --csv" in capsys.readouterr().err
