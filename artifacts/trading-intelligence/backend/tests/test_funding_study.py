"""Funding study: archive parsing, timing and no look-ahead. No network."""

import random
from datetime import UTC, date, datetime

from app.research import binance_history, funding_study
from tests.test_research_studies import archive


def test_funding_rows_are_summed_per_utc_day():
    text = (
        "calc_time,funding_interval_hours,last_funding_rate\n"
        "1577836800000,8,0.0001\n1577894400005,8,0.0002\n1577923200000,8,-0.0003\n"
    )
    rows = binance_history.parse_funding(archive(text))
    assert rows[0] == (datetime(2020, 1, 1, tzinfo=UTC), 0.0001)
    totals = funding_study.daily_funding(rows)
    assert round(totals[date(2020, 1, 1)], 6) == 0.0003
    assert totals[date(2020, 1, 2)] == -0.0003


def test_ties_with_the_usual_rate_are_not_a_signal():
    flat = [0.0003] * 400
    assert not any(funding_study.signals(flat))
    assert funding_study.signals([*flat, 0.001])[-1]


def test_position_is_closed_the_day_after_a_signal_for_the_chosen_days():
    signal = [False, True, False, False, False, False]
    assert funding_study.positions(signal, 3) == [1, 1, 0, 0, 0, 1]
    signal[3] = True  # a repeat starts the count again
    assert funding_study.positions(signal, 3) == [1, 1, 0, 0, 0, 0]


def test_no_look_ahead():
    rng = random.Random(1)
    funding = [rng.random() for _ in range(500)]
    full = funding_study.positions(funding_study.signals(funding))
    changed = funding[:450] + [9.0] * 50
    assert funding_study.positions(funding_study.signals(changed))[:451] == full[:451]


def test_forward_return_starts_at_the_next_open():
    opens = [1.0, 100.0, 110.0, 121.0]
    high, other = funding_study.forward_returns(opens, [True, False, False, False], range(4), 1)
    assert [round(x, 6) for x in high] == [10.0] and [round(x, 6) for x in other] == [10.0]
