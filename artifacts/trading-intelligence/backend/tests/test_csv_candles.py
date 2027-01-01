"""CSV import for historical candles, and the fx market calendar."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from app.analytics import compute
from app.analytics.context import is_market_closure
from app.data.csv_candles import CsvCandleSource, CsvFormatError, load_csv, parse_csv
from app.research.backtest import main as backtest_main
from app.research.backtest import run_backtest

MT5_HEADER = "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"


def fx_rows(start, bars, step=timedelta(minutes=15), seed=7, server_offset_h=2):
    """Synthetic FX-like bars in broker server time, skipping the weekend close.

    The market is open Sun 22:00 UTC to Fri 22:00 UTC. Returns (server_time, o, h, l, c).
    """
    rng = random.Random(seed)
    price, t, out = 1.1, start, []
    while len(out) < bars:
        utc_open = not (
            (t.weekday() == 4 and t.hour >= 22)
            or t.weekday() == 5
            or (t.weekday() == 6 and t.hour < 22)
        )
        if utc_open:
            o = price
            c = o * (1 + rng.gauss(0.00002, 0.0008))
            h = max(o, c) * (1 + abs(rng.gauss(0, 0.0003)))
            lo = min(o, c) * (1 - abs(rng.gauss(0, 0.0003)))
            out.append((t + timedelta(hours=server_offset_h), o, h, lo, c))
            price = c
        t += step
    return out


def mt5_text(rows):
    lines = [MT5_HEADER]
    for ts, o, h, lo, c in rows:
        lines.append(
            f"{ts:%Y.%m.%d}\t{ts:%H:%M:%S}\t{o:.5f}\t{h:.5f}\t{lo:.5f}\t{c:.5f}\t100\t0\t8"
        )
    return "\n".join(lines) + "\n"


START = datetime(2024, 3, 4)  # a Monday


def test_mt5_export_with_tz_offset():
    candles, report = parse_csv(mt5_text(fx_rows(START, 50)), tz_offset_hours=2)
    assert report.layout == "mt5" and report.rows_loaded == 50 and not report.rejected
    assert candles[0].timestamp == datetime(2024, 3, 4, 0, 0, tzinfo=UTC)
    assert report.detected_interval == timedelta(minutes=15)


def test_mt4_headerless_and_generic_layouts():
    mt4 = "2024.03.04,00:00,1.1,1.101,1.099,1.1005,10\n2024.03.04,00:15,1.1005,1.102,1.1,1.101,12\n"
    candles, report = parse_csv(mt4)
    assert report.layout == "mt4" and len(candles) == 2 and candles[1].close == 1.101
    generic = (
        "timestamp;open;high;low;close\n"
        "2024-03-04T00:00:00Z;1.1;1.101;1.099;1.1005\n"
        "2024-03-04T00:15:00+00:00;1.1005;1.102;1.1;1.101\n"
    )
    candles, report = parse_csv(generic)
    assert report.layout == "generic" and len(candles) == 2
    assert candles[0].timestamp.tzinfo is not None


def test_bad_rows_rejected_not_repaired():
    text = (
        "timestamp,open,high,low,close\n"
        "2024-03-04T00:00:00Z,1.1,1.101,1.099,1.1005\n"
        "2024-03-04T00:15:00Z,1.1,1.0,1.099,1.1005\n"  # high below open
        "2024-03-04T00:30:00Z,0,1.0,0,0.5\n"  # non-positive
        "2024-03-04T00:45:00Z,abc,1,1,1\n"  # unparseable
        "2024-03-04T00:00:00Z,1.2,1.3,1.1,1.2\n"  # duplicate timestamp
        "2024-03-04T01:00:00Z,1.1,1.102,1.098,1.1\n"
    )
    candles, report = parse_csv(text)
    assert len(candles) == 2 and candles[0].open == 1.1
    assert report.rejected == {
        "inconsistent_ohlc": 1,
        "non_positive_price": 1,
        "unparseable": 1,
    }
    assert report.duplicates == 1


def test_unsorted_input_is_sorted():
    text = (
        "timestamp,open,high,low,close\n"
        "2024-03-04T00:15:00Z,1.1,1.101,1.099,1.1\n"
        "2024-03-04T00:00:00Z,1.1,1.101,1.099,1.1\n"
    )
    candles, _ = parse_csv(text)
    assert candles[0].timestamp < candles[1].timestamp


def test_unrecognised_layout():
    with pytest.raises(CsvFormatError):
        parse_csv("foo,bar\n1,2\n")
    with pytest.raises(CsvFormatError):
        parse_csv("")


def test_m1_resampled_to_m15(tmp_path):
    rows = fx_rows(START, 60, step=timedelta(minutes=1))
    path = tmp_path / "EURUSD.csv"
    path.write_text(mt5_text(rows))
    candles, report = load_csv(path, tz_offset_hours=2)
    assert report.resampled and len(candles) == 4
    first = rows[:15]
    assert candles[0].open == round(first[0][1], 5)
    assert candles[0].high == max(round(r[2], 5) for r in first)
    assert candles[0].low == min(round(r[3], 5) for r in first)
    assert candles[0].close == round(first[-1][4], 5)


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-8-sig", "utf-8"])
def test_file_encodings(tmp_path, encoding):
    path = tmp_path / "EURUSD.csv"
    path.write_bytes(mt5_text(fx_rows(START, 20)).encode(encoding))
    candles, report = load_csv(path, tz_offset_hours=2)
    assert report.layout == "mt5" and len(candles) == 20 and not report.rejected


def test_hourly_data_rejected(tmp_path):
    path = tmp_path / "H1.csv"
    path.write_text(mt5_text(fx_rows(START, 10, step=timedelta(hours=1))))
    with pytest.raises(CsvFormatError, match="15-minute"):
        load_csv(path)


def test_date_range_clip(tmp_path):
    path = tmp_path / "EURUSD.csv"
    path.write_text(mt5_text(fx_rows(START, 96 * 3)))
    candles, _ = load_csv(
        path, 2, start=datetime(2024, 3, 5, tzinfo=UTC), end=datetime(2024, 3, 6, tzinfo=UTC)
    )
    assert len(candles) == 96
    assert candles[0].timestamp == datetime(2024, 3, 5, tzinfo=UTC)


def test_csv_candle_source(tmp_path):
    (tmp_path / "EURUSD.csv").write_text(mt5_text(fx_rows(START, 120)))
    source = CsvCandleSource(tmp_path, tz_offset_hours=2)
    assert len(source.get_candles("eurusd", 100)) == 100
    with pytest.raises(KeyError):
        source.get_candles("GBPUSD", 10)


# --- market calendar ------------------------------------------------------------------


def _utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_weekend_is_a_closure_for_fx_only():
    fri, sun = _utc(2024, 3, 8, 21, 45), _utc(2024, 3, 10, 22, 0)
    assert is_market_closure(fri, sun, "fx")
    assert not is_market_closure(fri, sun, "24x7")


def test_midweek_gap_is_not_a_closure():
    assert not is_market_closure(_utc(2024, 3, 6, 10, 0), _utc(2024, 3, 6, 12, 0), "fx")
    # Too long to be a weekend.
    assert not is_market_closure(_utc(2024, 3, 7, 10, 0), _utc(2024, 3, 11, 0, 0), "fx")


def test_christmas_is_a_closure():
    assert is_market_closure(_utc(2024, 12, 24, 21, 45), _utc(2024, 12, 26, 0, 0), "fx")


def test_weekend_window_is_ok_with_fx_calendar_but_degraded_without():
    rows = fx_rows(START, 96 * 5 + 40)  # runs past the first weekend
    candles, _ = parse_csv(mt5_text(rows), tz_offset_hours=2)
    idx = next(
        i
        for i in range(1, len(candles))
        if candles[i].timestamp - candles[i - 1].timestamp > timedelta(hours=1)
    )
    window = candles[idx - 60 : idx + 20]
    fx = compute(window, "EURUSD", "c", calendar="fx")
    strict = compute(window, "EURUSD", "c", calendar="24x7")
    assert all(s.dataQuality == "OK" for s in fx.signals)
    assert all(s.dataQuality == "DEGRADED" for s in strict.signals)


def test_missing_midweek_bars_still_degrade_with_fx_calendar():
    candles, _ = parse_csv(mt5_text(fx_rows(START, 120)), tz_offset_hours=2)
    del candles[100:104]  # an hour missing on a Monday
    report = compute(candles, "EURUSD", "c", calendar="fx")
    assert all(s.dataQuality == "DEGRADED" for s in report.signals)


# --- backtest on CSV ------------------------------------------------------------------


def test_backtest_on_csv_with_weekends(tmp_path):
    candles, _ = parse_csv(mt5_text(fx_rows(START, 96 * 12)), tz_offset_hours=2)
    fx = run_backtest(candles, "EURUSD", calendar="fx")
    strict = run_backtest(candles, "EURUSD", calendar="24x7")
    assert fx.degraded_cycles == 0
    assert strict.degraded_cycles > 0
    assert fx.cycles == fx.holds + fx.entries_proposed
    assert (
        run_backtest(candles, "EURUSD", calendar="fx").decision_log_sha256 == fx.decision_log_sha256
    )


def test_backtest_cli_with_csv(tmp_path, capsys):
    import json

    path = tmp_path / "EURUSD.csv"
    path.write_text(mt5_text(fx_rows(START, 96 * 6)))
    backtest_main(["--csv", str(path), "--tz-offset-hours", "2", "--start", "2024-03-05"])
    out = json.loads(capsys.readouterr().out)
    assert out["load"]["layout"] == "mt5"
    assert out["load"]["first"].startswith("2024-03-05")
    assert out["backtest"]["symbol"] == "EURUSD"
    assert "HISTORICAL" in out["backtest"]["data_source"]


def test_backtest_cli_rejects_missing_file(tmp_path):
    with pytest.raises(SystemExit):
        backtest_main(["--csv", str(tmp_path / "nope.csv")])
