"""Pattern lab: setups are valid, no look-ahead, correct costs and sides. No network."""

from datetime import date

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")

from app.research import lab, squeeze_study  # noqa: E402
from app.research import multi_coin_study as multi  # noqa: E402


def market(days=400, coins=40, seed=1):
    rng = np.random.default_rng(seed)
    index = pd.date_range("2020-09-01", periods=days)
    names = [f"C{i}" for i in range(coins)]
    steps = pd.DataFrame(rng.normal(0, 0.03, (days, coins)), index, names)
    close = 100 * np.exp(steps.cumsum())
    return {
        "open": close.shift(1).fillna(100.0),
        "close": close,
        "volume": pd.DataFrame(rng.uniform(1, 9, (days, coins)), index, names),
        "funding": pd.DataFrame(rng.normal(0, 1e-4, (days, coins)), index, names),
    }


def multi_setups():
    return {k: s for k, s in lab.setups().items() if s["engine"] == "multi_coin"}


def test_every_setup_file_is_valid():
    assert {"trend_both", "squeeze_fade"} <= set(lab.setups())


def test_a_misspelled_key_is_refused():
    setup = lab.setups()["trend_both"]
    with pytest.raises(ValueError, match="lookback"):
        lab.check("x", setup | {"rule": setup["rule"] | {"lookback": 9}})


def test_setups_match_the_first_study():
    d = market()
    args = [d[k] for k in ("close", "volume", "funding")]
    study, found = multi.weights(*args), lab.picker(multi_setups())(*args)
    names = {"trend_both": "trend", "funding_carry": "funding"}
    for name in multi_setups():
        pd.testing.assert_series_equal(found[name], study[names.get(name, name)], check_names=False)


def test_no_leverage_and_both_sides_are_equal():
    d = market()
    found = lab.picker(multi_setups())(d["close"], d["volume"], d["funding"])
    assert all(w.abs().sum() <= 1 + 1e-9 for w in found.values())
    assert abs(found["momentum"].sum()) < 1e-9 and (found["trend_long"] >= 0).all()


def test_the_future_does_not_change_past_weeks():
    d, cut = market(), pd.Timestamp("2021-06-07")
    pick = lab.picker(multi_setups())
    before = multi.simulate(d, pick)[0]
    for table in d.values():
        table.loc[table.index > cut] *= 3
    after = multi.simulate(d, pick)[0]
    past = before.index < cut
    pd.testing.assert_frame_equal(before[past], after[past])
    assert not before[~past].equals(after[~past])


def test_a_coin_that_stops_trading_is_closed_at_its_last_price():
    d = market(days=140, coins=1)
    for table in d.values():
        table.iloc[:] = table.iloc[:] * 0 + 1.0
    d["funding"] *= 0
    d["close"].loc["2021-01-06"] = 0.1
    for table in d.values():
        table.loc["2021-01-07":] = np.nan
    everything = lambda c, v, f: {"market": pd.Series(1.0, c.columns)}  # noqa: E731
    gross, _ = multi.simulate(d, everything)
    assert gross["market"].iloc[0] == pytest.approx(-0.9)


def test_squeeze_short_pays_costs_and_receives_funding():
    opens, funding = np.array([100.0, 90.0]), np.array([0.001, 0.0])
    got = squeeze_study.trade_return(opens, funding, (0, 1, -1), (0, 0.0014))
    assert got == pytest.approx(0.1 + 0.001 - 0.0014)


def test_squeeze_trades_start_the_day_after_and_do_not_overlap():
    signal = np.array([0, 1, -1, 0, 1, 0, 0, 0])
    assert squeeze_study.trades(signal, 0, 7, 2) == [(2, 4, 1), (5, 7, 1)]


def test_pass_needs_a_gain_in_both_periods():
    good, bad = {"total": 0.5}, {"total": -0.11}
    assert lab.passed({"parts": [good, good], "luck": 0.001}, 0.008)
    assert not lab.passed({"parts": [good, bad], "luck": 0.001}, 0.008)
    assert not lab.passed({"parts": [good, None], "luck": 0.001}, 0.008)


def test_latest_month_falls_back_when_december_is_not_published(monkeypatch):
    def missing(folder, name):
        raise lab.urllib.error.HTTPError(name, 404, "not found", None, None)

    monkeypatch.setattr(lab, "_file", missing)
    assert lab.latest_month_end(date(2027, 1, 1)) == lab.FROZEN
