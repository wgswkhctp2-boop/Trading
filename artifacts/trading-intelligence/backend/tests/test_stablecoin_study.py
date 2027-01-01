"""Stablecoin study: parsing, publication lag and no look-ahead. No network."""

import random
from datetime import date, timedelta

import pytest

from app.research import stablecoin_later
from app.research import stablecoin_study as study

# 2024-01-01 is a Monday.
DAYS = [date(2024, 1, 1) + timedelta(days=i) for i in range(200)]


def test_rows_without_a_supply_are_skipped():
    text = "time,PriceUSD,SplyCur\n2024-01-01,1,100.5\n2024-01-02,1,\n"
    assert study.parse_supply(text) == {date(2024, 1, 1): 100.5}


def test_monday_uses_supply_up_to_saturday_only():
    monday = 42
    assert DAYS[monday].weekday() == 0
    jump_on_saturday = [100.0] * (monday - 2) + [110.0] * (202 - monday)
    jump_on_sunday = [100.0] * (monday - 1) + [110.0] * (201 - monday)
    assert study.positions(DAYS, jump_on_saturday)[monday] == 1
    assert study.positions(DAYS, jump_on_sunday)[monday : monday + 8] == [0] * 7 + [1]


def test_growth_must_exceed_the_threshold():
    assert not any(study.positions(DAYS, [100.0] * 200, percent=0))


def test_no_look_ahead_and_changes_only_on_mondays():
    rng = random.Random(1)
    supply = [100 + rng.random() * 4 for _ in DAYS]
    full = study.positions(DAYS, supply)
    changed = study.positions(DAYS, supply[:150] + [1e6] * 50)
    assert changed[:152] == full[:152]
    moves = [i for i in range(1, 200) if full[i] != full[i - 1]]
    assert moves and all(DAYS[i].weekday() == 0 for i in moves)


def test_changed_download_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "CACHE", tmp_path / "binance")
    monkeypatch.setattr(study, "_get", lambda url: b"time,SplyCur\n")
    with pytest.raises(RuntimeError, match="checksum"):
        study.load_supply("usdt")


def test_weekly_returns_are_split_by_signal():
    opens = [100.0] * 7 + [110.0] * 7 + [99.0]
    held = [1] * 7 + [0] * 8
    on, off = study.weekly_returns(opens, DAYS, held, range(15))
    assert on == [pytest.approx(10)] and off == [pytest.approx(-10)]


def test_llama_rows_keep_their_utc_date():
    body = (
        b'[{"date":"1704067200","totalCirculating":{"peggedUSD":5.5}},'
        b'{"date":"1704153600","totalCirculating":{}}]'
    )
    assert stablecoin_later.parse_llama(body) == {date(2024, 1, 1): 5.5}
