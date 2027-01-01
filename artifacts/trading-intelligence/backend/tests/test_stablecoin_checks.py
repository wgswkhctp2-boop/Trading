"""Follow-up checks: the trend control and the averaged rule. No network."""

from datetime import date, timedelta

import pytest

from app.research import stablecoin_checks as checks


def test_a_signal_that_only_copies_the_trend_has_no_effect_within_it():
    trend = [True] * 10 + [False] * 10
    returns = [5.0] * 10 + [-5.0] * 10
    signal = [1] * 9 + [0] + [0] * 9 + [1]
    assert checks.effect_within_trend(returns, signal, trend) == pytest.approx(0)


def test_a_real_effect_inside_each_trend_is_found():
    signal = [1, 0, 0, 1, 0, 1, 1, 0, 1, 0, 0, 0, 1, 1, 0, 1] * 3
    trend = [i % 24 < 12 for i in range(48)]
    returns = [2.0 * s + (5 if t else -5) for s, t in zip(signal, trend, strict=True)]
    assert checks.effect_within_trend(returns, signal, trend) == pytest.approx(2)
    assert checks.effect_luck([0.0] * 48, signal, trend) == 1


def test_average_position_is_between_out_and_fully_in():
    days = [date(2024, 1, 1) + timedelta(days=i) for i in range(150)]
    growing = checks.average_position(days, [1.001**i for i in range(150)])
    assert growing[0] == 0 and 0 < growing[-1] < 1
    assert checks.average_position(days, [1.01**i for i in range(150)])[-1] == 1


def test_drawdown_luck_rewards_missing_the_crash():
    opens = [100.0] * 100 + [50.0] * 101
    held = [0 if 95 <= i < 105 else 1 for i in range(200)]
    assert checks.drawdown_luck(opens, held) < 0.1
