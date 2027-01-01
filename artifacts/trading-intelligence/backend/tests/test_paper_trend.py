"""The weekly 100-day trend strategy on the paper account. 2024-01-01 is a Monday."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.domain.ports import MarketDataUnavailable
from app.domain.quotes import Quote
from app.domain.schemas import MarketCandle
from app.paper import run
from app.paper.broker import PaperBroker
from app.paper.models import ExitReason, Side
from app.paper.trend import TrendSession, sunday_trend, week_start
from app.services.demo_trading import demo_trading_service

S = "BTCUSD"
MONDAY = datetime(2024, 1, 1, tzinfo=UTC)
DAY = timedelta(days=1)


class Market:
    """A price, a clock and daily closes; a missing day is 100."""

    def __init__(self, sunday=110.0):
        self.now = MONDAY + timedelta(minutes=1)
        self.price = 110
        self.closes = {MONDAY - DAY: sunday}
        self.missing = set()
        self.down = False
        self.requests = 0

    def get_quote(self, symbol):
        if self.down:
            raise MarketDataUnavailable("down")
        return Quote(symbol, D(self.price), D(self.price), D(self.price), self.now)

    def daily(self, count):
        self.requests += 1
        midnight = self.now.replace(hour=0, minute=0, second=0)
        days = [midnight - DAY * i for i in range(count, 0, -1)]
        return [
            MarketCandle(timestamp=t, open=c, high=c, low=c, close=c)
            for t in days
            if t not in self.missing
            for c in [self.closes.get(t, 100.0)]
        ]


def start(market, broker=None, limited=True):
    broker = broker or PaperBroker(market, clock=lambda: market.now)
    risk = demo_trading_service.get_risk_settings if limited else None
    return broker, TrendSession(S, market.daily, broker, risk, lambda: market.now)


def test_buys_above_the_average_and_risks_half_a_percent():
    market = Market()
    broker, session = start(market)
    session.step()
    session.step()
    (position,) = broker.positions
    assert position.side is Side.BUY and position.take_profit is None and position.leverage == 1
    assert position.stop_loss == position.entry_price * D("0.8")
    assert market.requests == 1  # one download a week is enough
    market.price = position.stop_loss
    session.step()
    assert position.exit_reason is ExitReason.STOP_LOSS
    assert D("-50.1") < position.net_pnl < D("-49.9")  # costs included


@pytest.mark.parametrize("sunday", [90.0, 100.0])
def test_stays_in_cash_at_or_below_the_average_and_never_goes_short(sunday):
    broker, session = start(Market(sunday))
    session.step()
    assert not broker.positions


def test_only_a_sunday_close_can_end_the_position():
    market = Market()
    broker, session = start(market)
    session.step()
    market.price = 95
    for day in range(6):
        market.now = MONDAY + DAY * day + timedelta(hours=12)
        session.step()
    assert broker.open_positions
    market.closes[MONDAY + DAY * 6] = 95.0
    market.now = MONDAY + DAY * 7 + timedelta(seconds=5)
    session.step()
    assert broker.positions[0].exit_reason is ExitReason.SIGNAL
    session.step()
    assert len(broker.positions) == 1


def test_after_a_stop_it_waits_for_the_next_sunday():
    market = Market()
    broker, session = start(market)
    session.step()
    market.price, market.now = 80, MONDAY + DAY * 2
    session.step()
    market.price, market.now = 110, MONDAY + DAY * 3
    session.step()
    _, restarted = start(market, broker)
    restarted.step()
    assert len(broker.positions) == 1
    market.closes[MONDAY + DAY * 6] = 110.0
    market.now = MONDAY + DAY * 7 + timedelta(minutes=1)
    session.step()
    assert len(broker.open_positions) == 1


def test_a_restart_midweek_keeps_the_position_and_opens_no_second_one():
    market = Market()
    broker, session = start(market)
    session.step()
    market.now = MONDAY + DAY * 3
    _, restarted = start(market, broker)
    restarted.step()
    assert len(broker.positions) == 1 and broker.open_positions


def test_a_missing_sunday_candle_is_retried_not_guessed():
    market = Market()
    market.missing.add(MONDAY - DAY)
    broker, session = start(market)
    session.step()
    assert not broker.positions
    market.missing.clear()
    session.step()
    assert broker.open_positions


def test_a_gap_in_the_hundred_days_is_refused():
    market = Market()
    market.missing.add(MONDAY - DAY * 50)
    with pytest.raises(MarketDataUnavailable):
        sunday_trend(market.daily(108), MONDAY)


def test_an_outage_at_the_exit_is_retried():
    market = Market()
    broker, session = start(market)
    session.step()
    market.closes[MONDAY + DAY * 6] = 90.0
    market.now, market.down = MONDAY + DAY * 7 + timedelta(minutes=1), True
    session.step()
    assert broker.open_positions
    market.down = False
    session.step()
    assert not broker.open_positions


def test_drawdown_limit_blocks_entries():
    market = Market()
    broker, session = start(market)
    broker.peak_equity = D(11000)
    session.step()
    assert not broker.positions
    broker.reset_drawdown()
    session.step()
    assert broker.open_positions


def test_with_the_risk_agent_paused_it_uses_the_whole_account_and_no_limits():
    market = Market()
    broker, session = start(market, limited=False)
    broker.peak_equity = D(20000)  # a 50% drawdown would stop the risk agent
    session.step()
    (position,) = broker.positions
    assert 9999 < position.margin + position.entry_fee <= 10000
    assert position.stop_loss == position.entry_price * D("0.8")
    market.price = position.stop_loss
    session.step()
    assert D(-2100) < position.net_pnl < D(-2000)  # the stop still works


def test_week_starts_on_monday_utc():
    sunday_night = datetime(2024, 1, 7, 23, 59, tzinfo=UTC)
    assert week_start(sunday_night) == MONDAY
    assert week_start(sunday_night + timedelta(minutes=1)) == MONDAY + DAY * 7
    warsaw = datetime.fromisoformat("2024-01-08T00:30:00+01:00")  # still Sunday in UTC
    assert week_start(warsaw) == MONDAY


@pytest.mark.parametrize(
    "extra",
    [
        ["--csv", "x.csv"],
        ["--leverage", "2"],
        ["--reset-drawdown"],
        ["--strategy", "intraday", "--risk-agent", "off"],
    ],
)
def test_options_that_do_not_fit_together_are_refused(extra):
    with pytest.raises(SystemExit):
        run.main(extra)
