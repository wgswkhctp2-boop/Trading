"""Paper broker: fills, costs, leverage, stops and the 10-second price rule."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.domain.ports import MarketDataUnavailable
from app.domain.quotes import Quote
from app.paper.broker import OrderRejected, PaperBroker
from app.paper.models import Bar, BrokerConfig, ExitReason, OrderStatus, OrderType, Side

S = "BTCUSD"
T0 = datetime(2026, 1, 1, tzinfo=UTC)
NO_COST = BrokerConfig(fee_rate=D(0), slippage_rate=D(0))


def q(bid, ask=None, time=T0):
    return Quote(S, D(bid), D(bid if ask is None else ask), D(bid), time)


class FakeProvider:
    def __init__(self, quote):
        self.quote = quote

    def get_quote(self, symbol):
        if self.quote is None:
            raise MarketDataUnavailable("down")
        return self.quote


def make(quote=None, config=None, now=T0):
    provider = FakeProvider(quote or q(100))
    return PaperBroker(provider, config, lambda: now), provider


def bar(o, h, lo, c):
    return Bar(q(o), q(h), q(lo), q(c))


def test_long_round_trip_with_costs():
    broker, provider = make(q(99, 101))
    assert broker.balance == 10000
    broker.submit_order(S, Side.BUY, D(10), D(90))
    entry = D(101) * D("1.0005")
    assert broker.positions[0].entry_price == entry
    assert broker.balance == 10000 - entry * 10 * D("0.004")
    provider.quote = q(110, 112)
    position = broker.close_position(1)
    exit_ = D(110) * D("0.9995")
    expected = (exit_ - entry) * 10 - (exit_ + entry) * 10 * D("0.004")
    assert position.net_pnl == expected
    assert broker.balance == broker.equity == 10000 + expected


def test_short_round_trip_with_costs():
    broker, provider = make(q(99, 101))
    broker.submit_order(S, Side.SELL, D(10), D(120))
    entry = D(99) * D("0.9995")
    provider.quote = q(88, 90)
    broker.close_position(1)
    exit_ = D(90) * D("1.0005")
    assert broker.balance == 10000 + (entry - exit_) * 10 - (exit_ + entry) * 10 * D("0.004")


@pytest.mark.parametrize("age,ok", [(10, True), (10.1, False), (-11, False)])
def test_quote_age_limit(age, ok):
    broker, _ = make(q(100, time=T0 - timedelta(seconds=age)))
    if ok:
        broker.submit_order(S, Side.BUY, D(1), D(90))
    else:
        with pytest.raises(OrderRejected, match="stale"):
            broker.submit_order(S, Side.BUY, D(1), D(90))
        assert not broker.positions


def test_stale_quote_does_not_fill_limit_or_trigger_stop():
    broker, provider = make(config=NO_COST)
    broker.submit_order(S, Side.BUY, D(1), D(90))
    broker.submit_order(S, Side.BUY, D(1), D(70), order_type=OrderType.LIMIT, limit_price=D(85))
    provider.quote = q(80, time=T0 - timedelta(seconds=11))
    assert broker.poll(S) is False
    assert len(broker.open_positions) == len(broker.open_orders) == 1


def test_no_price_rejects_order():
    broker, provider = make()
    provider.quote = None
    with pytest.raises(OrderRejected, match="No price"):
        broker.submit_order(S, Side.BUY, D(1), D(90))


@pytest.mark.parametrize(
    "side,kwargs",
    [
        (Side.BUY, dict(stop_loss=None)),
        (Side.BUY, dict(stop_loss=D(100))),
        (Side.SELL, dict(stop_loss=D(100))),
        (Side.BUY, dict(stop_loss=D(90), take_profit=D(99))),
        (Side.SELL, dict(stop_loss=D(110), take_profit=D(101))),
        (Side.BUY, dict(stop_loss=D(90), leverage=D(6))),
        (Side.BUY, dict(stop_loss=D(90), leverage=D("0.5"))),
        (Side.BUY, dict(stop_loss=D(90), quantity=D(-1))),
        (Side.BUY, dict(stop_loss=D(90), quantity=D("NaN"))),
        (Side.BUY, dict(stop_loss=D(90), quantity=1.5)),
        (Side.BUY, dict(stop_loss=D(90), order_type=OrderType.LIMIT)),
        (Side.BUY, dict(stop_loss=D(90), limit_price=D(99))),
        (Side.BUY, dict(stop_loss=D(80), leverage=D(5))),  # liquidation at 80.5
        (Side.SELL, dict(stop_loss=D(120), leverage=D(5))),  # liquidation at 119.5
    ],
)
def test_invalid_orders_are_rejected(side, kwargs):
    broker, _ = make(config=NO_COST)
    with pytest.raises(OrderRejected):
        broker.submit_order(S, side, **{"quantity": D(1), **kwargs})
    assert not broker.orders and broker.balance == 10000


def test_leverage_reduces_margin_not_pnl():
    broker, provider = make(config=NO_COST)
    with pytest.raises(OrderRejected, match="not enough"):
        broker.submit_order(S, Side.BUY, D(200), D(90))
    broker.submit_order(S, Side.BUY, D(200), D(90), leverage=D(4))
    assert broker.positions[0].margin == 5000
    assert broker.available_balance == 5000
    provider.quote = q(105)
    broker.close_position(1)
    assert broker.balance == 11000


@pytest.mark.parametrize("side,stop,gap", [(Side.BUY, 90, 75), (Side.SELL, 110, 125)])
def test_gap_past_liquidation(side, stop, gap):
    broker, provider = make(config=NO_COST)
    broker.submit_order(S, side, D(10), D(stop), leverage=D(5))
    provider.quote = q(gap)
    broker.poll(S)
    assert broker.positions[0].exit_reason is ExitReason.LIQUIDATION
    assert broker.balance == 9750


def test_live_stop_fills_at_worse_observed_price():
    broker, provider = make(config=NO_COST)
    broker.submit_order(S, Side.BUY, D(1), D(90))
    provider.quote = q(88)
    broker.poll(S)
    assert broker.positions[0].exit_reason is ExitReason.STOP_LOSS
    assert broker.positions[0].exit_price == 88


@pytest.mark.parametrize("side,stop,target", [(Side.BUY, 90, 110), (Side.SELL, 110, 90)])
def test_stop_wins_when_both_hit_in_one_candle(side, stop, target):
    broker, _ = make(config=NO_COST)
    broker.submit_order(S, side, D(1), D(stop), take_profit=D(target))
    broker.process_bar(S, bar(100, 115, 85, 100))
    assert broker.positions[0].exit_reason is ExitReason.STOP_LOSS
    assert broker.positions[0].exit_price == stop


def test_take_profit_never_worse_than_target_and_pays_fee():
    broker, _ = make()
    broker.submit_order(S, Side.BUY, D(1), D(90), take_profit=D(110))
    broker.process_bar(S, bar(100, 111, 99, 105))
    position = broker.positions[0]
    assert position.exit_price == 110
    assert position.exit_fee == D(110) * D("0.004")


def test_limit_waits_then_fills_and_reserves_funds():
    broker, provider = make(config=NO_COST)
    order = broker.submit_order(
        S, Side.BUY, D(10), D(80), order_type=OrderType.LIMIT, limit_price=D(95)
    )
    assert order.status is OrderStatus.OPEN and broker.available_balance == 9050
    provider.quote = q(94, 96)
    broker.poll(S)
    assert order.status is OrderStatus.OPEN  # the ask counts
    provider.quote = q(93, 94)
    broker.poll(S)
    assert order.status is OrderStatus.FILLED
    assert broker.positions[0].entry_price == 94
    assert broker.available_balance == 10000 - 940 - 10  # margin and the spread loss


def test_marketable_limit_never_worse_than_limit():
    broker, _ = make()
    broker.submit_order(S, Side.SELL, D(1), D(120), order_type=OrderType.LIMIT, limit_price=D(100))
    assert broker.positions[0].entry_price == 100


def test_limit_and_stop_in_same_candle_but_no_ambiguous_take_profit():
    broker, _ = make(config=NO_COST)
    for stop in (90, 80):
        broker.submit_order(
            S,
            Side.BUY,
            D(1),
            D(stop),
            order_type=OrderType.LIMIT,
            limit_price=D(95),
            take_profit=D(105),
        )
    broker.process_bar(S, bar(100, 106, 88, 100))
    stopped, still_open = broker.positions
    assert stopped.exit_reason is ExitReason.STOP_LOSS and stopped.exit_price == 90
    assert still_open.is_open


def test_limit_cancelled_when_funds_are_gone():
    broker, provider = make(config=NO_COST)
    broker.submit_order(S, Side.BUY, D(50), D(50))
    order = broker.submit_order(
        S, Side.BUY, D(60), D(50), order_type=OrderType.LIMIT, limit_price=D(80)
    )
    provider.quote = q(80)
    broker.poll(S)
    assert order.status is OrderStatus.CANCELLED and order.cancel_reason
    assert len(broker.positions) == 1


def test_cancel_order():
    broker, _ = make()
    order = broker.submit_order(
        S, Side.BUY, D(1), D(80), order_type=OrderType.LIMIT, limit_price=D(95)
    )
    broker.cancel_order(order.id)
    assert broker.available_balance == 10000
    with pytest.raises(ValueError):
        broker.cancel_order(order.id)


@pytest.mark.parametrize("side,stop", [(Side.BUY, 95), (Side.SELL, 105)])
def test_account_state_risk_equals_the_loss_when_the_stop_fills(side, stop):
    broker, provider = make()
    broker.submit_order(S, side, D(10), D(stop))
    state = broker.get_account_state()
    assert state.openPositions == 1 and state.dayPnlPercent < 0  # the entry fee is realised
    expected = broker.balance - D(str(state.openRiskPercent)) / 100 * broker.equity
    provider.quote = q(stop)
    broker.poll(S)
    assert float(broker.balance) == pytest.approx(float(expected))
    state = broker.get_account_state()
    assert state.openRiskPercent == 0 and state.drawdownPercent > 0


def test_pending_orders_count_towards_risk():
    broker, _ = make(config=NO_COST)
    broker.submit_order(S, Side.BUY, D(10), D(90), order_type=OrderType.LIMIT, limit_price=D(95))
    state = broker.get_account_state()
    assert state.openPositions == 1 and state.openRiskPercent == pytest.approx(0.5)


def test_yesterdays_loss_is_not_todays():
    now = [T0]
    provider = FakeProvider(q(100))
    broker = PaperBroker(provider, NO_COST, lambda: now[0])
    broker.submit_order(S, Side.BUY, D(10), D(90))
    provider.quote = q(90)
    broker.poll(S)
    assert broker.get_account_state().dayPnlPercent == pytest.approx(-100 / 9900 * 100)
    now[0] = T0 + timedelta(days=1)
    state = broker.get_account_state()
    assert state.dayPnlPercent == 0 and state.drawdownPercent == pytest.approx(1)


def test_supplied_quote_must_be_fresh_and_match():
    broker, _ = make()
    for bad in (q(100, time=T0 - timedelta(seconds=11)), Quote("X", D(1), D(1), D(1), T0)):
        with pytest.raises(OrderRejected):
            broker.submit_order(S, Side.BUY, D(1), D(90), quote=bad)
