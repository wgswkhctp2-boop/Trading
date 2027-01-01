"""The daily signal vote on the paper account. Votes are set by hand here; the signals
themselves are tested in test_daily_consensus.py."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.domain.ports import MarketDataUnavailable
from app.domain.quotes import Quote
from app.domain.schemas import MarketCandle
from app.paper import daily, run
from app.paper.broker import PaperBroker
from app.paper.daily import DailySession, closed_history
from app.paper.models import ExitReason, Side

S = "BTCUSD"
DAY = timedelta(days=1)
DAY1 = datetime(2026, 1, 1, tzinfo=UTC)


class Market:
    def __init__(self):
        self.now = DAY1 + timedelta(minutes=1)
        self.price = 110
        self.missing = set()
        self.down = False
        self.requests = 0

    def get_quote(self, symbol):
        if self.down:
            raise MarketDataUnavailable("down")
        return Quote(symbol, D(self.price), D(self.price), D(self.price), self.now)

    def candles(self, count):
        self.requests += 1
        midnight = self.now.replace(hour=0, minute=0, second=0)
        days = [midnight - DAY * i for i in range(count, 0, -1)]
        return [
            MarketCandle(timestamp=t, open=100, high=100, low=100, close=100)
            for t in days
            if t not in self.missing
        ]


@pytest.fixture
def vote(monkeypatch):
    def set_votes(count):
        monkeypatch.setattr(daily, "votes", lambda _: {f"s{i}": i < count for i in range(4)})

    set_votes(3)
    return set_votes


def start(market, broker=None):
    broker = broker or PaperBroker(market, clock=lambda: market.now)
    return broker, DailySession(S, market.candles, broker, lambda: market.now)


def next_day(market, session):
    market.now += DAY
    session.step()


def test_buys_when_three_agree_and_risks_two_percent(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    session.step()
    (position,) = broker.positions
    assert position.side is Side.BUY and position.take_profit is None and position.leverage == 1
    assert position.stop_loss == position.entry_price * D("0.8")
    assert market.requests == 1  # one download a day is enough
    market.price = position.stop_loss
    session.step()
    assert position.exit_reason is ExitReason.STOP_LOSS
    assert D("-200.1") < position.net_pnl < D("-199.9")  # costs included


def test_opens_on_any_day_not_only_once_a_week(vote):
    market = Market()
    vote(2)
    broker, session = start(market)
    session.step()
    for _ in range(2):
        next_day(market, session)
    assert not broker.positions
    vote(3)
    next_day(market, session)
    assert broker.open_positions


def test_two_votes_keep_the_position_and_one_closes_it(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    vote(2)
    next_day(market, session)
    assert broker.open_positions
    vote(1)
    next_day(market, session)
    assert broker.positions[0].exit_reason is ExitReason.SIGNAL
    vote(3)
    next_day(market, session)
    assert len(broker.positions) == 2


def test_the_vote_changes_only_with_a_new_daily_candle(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    vote(0)
    market.now += timedelta(hours=23)
    session.step()
    assert broker.open_positions


def test_after_a_stop_it_waits_for_the_next_day(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    market.price, market.now = 80, market.now + timedelta(hours=2)
    session.step()
    market.price, market.now = 110, market.now + timedelta(hours=2)
    _, restarted = start(market, broker)
    restarted.step()
    assert len(broker.positions) == 1
    next_day(market, restarted)
    assert len(broker.open_positions) == 1


def test_a_restart_keeps_the_position_and_opens_no_second_one(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    vote(2)
    _, restarted = start(market, broker)
    restarted.step()
    assert len(broker.positions) == 1 and broker.open_positions


def test_a_missing_candle_is_retried_not_guessed(vote):
    market = Market()
    market.missing.add(DAY1 - DAY)
    broker, session = start(market)
    session.step()
    assert not broker.positions
    market.missing.clear()
    session.step()
    assert broker.open_positions


def test_a_gap_in_the_history_is_refused():
    market = Market()
    market.missing.add(DAY1 - DAY * 150)
    with pytest.raises(MarketDataUnavailable):
        closed_history(market.candles(301), DAY1)


def test_an_outage_at_the_exit_is_retried(vote):
    market = Market()
    broker, session = start(market)
    session.step()
    vote(0)
    market.down = True
    next_day(market, session)
    assert broker.open_positions
    market.down = False
    session.step()
    assert not broker.open_positions


def test_drawdown_limit_blocks_entries(vote):
    market = Market()
    broker, session = start(market)
    broker.peak_equity = D(11700)  # 14.5% below the peak: allowed
    session.step()
    assert broker.open_positions
    broker, session = start(market)
    broker.peak_equity = D(11800)  # 15.3%
    session.step()
    assert not broker.positions
    broker.reset_drawdown()
    session.step()
    assert broker.open_positions


@pytest.mark.parametrize("extra", [["--csv", "x.csv"], ["--leverage", "2"]])
def test_intraday_options_are_refused_for_the_daily_strategy(extra):
    with pytest.raises(SystemExit):
        run.main(extra)
