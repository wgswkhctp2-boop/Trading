"""Trade audit: arithmetic, strict file reading, and honest verdicts."""

import csv
import io
import json
import random
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.domain.schemas import TradeAuditInput
from app.main import app
from app.paper import run
from app.services.trade_audit import TradeFileError, audit

HEADER = "opened_at,closed_at,symbol,side,quantity,entry_price,exit_price,fee"
T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def report(text, fee=0.0, balance=10_000.0):
    return audit(TradeAuditInput(csv=text, startingBalance=balance, feePercentPerSide=fee))


def history(returns, per_day=1, side="long"):
    """One trade of 100 USD per return (a fraction)."""
    rows = [HEADER]
    for i, value in enumerate(returns):
        start = T0 + timedelta(days=i // per_day, minutes=10 * (i % per_day))
        end = start + timedelta(minutes=5)
        rows.append(f"{start.isoformat()},{end.isoformat()},X,{side},1,100,{100 * (1 + value)},0")
    return "\n".join(rows)


def test_long_short_and_both_kinds_of_fee():
    text = "\n".join(
        [
            HEADER,
            "2026-01-01T00:00:00Z,2026-01-01T01:00:00Z,BTCUSD,long,2,100,110,1.5",
            "2026-01-02T00:00:00Z,2026-01-02T01:00:00Z,BTCUSD,sell,1,100,120,",
        ]
    )
    r = report(text, fee=0.5, balance=1000)
    assert r.grossPnl == pytest.approx(20 - 20)
    assert r.costs == pytest.approx(1.5 + 220 * 0.005)
    assert r.finalBalance == pytest.approx(1000 - 2.6)
    assert r.winRate == 50 and r.marketChangePercent == pytest.approx(20)
    assert r.maxDrawdownPercent == pytest.approx(21.1 / 1018.5 * 100)
    assert r.verdict == "TOO_FEW_TRADES"
    assert [p.afterCosts for p in r.equityCurve] == pytest.approx([1000, 1018.5, 997.4])


def test_semicolons_and_decimal_commas():
    text = (
        "Opened;Closed;Direction;Qty;Entry;Exit\n"
        "2026-01-01 10:00;2026-01-01 11:00;Buy;0,5;100,5;101,5\n"
    )
    assert report(text).grossPnl == pytest.approx(0.5)


@pytest.mark.parametrize(
    "row,message",
    [
        ("x,2026-01-02,X,long,1,1,1,0", "opened_at"),
        ("2026-01-02,2026-01-01,X,long,1,1,1,0", "before"),
        ("2026-01-01,2026-01-02,X,up,1,1,1,0", "side"),
        ("2026-01-01,2026-01-02,X,long,0,1,1,0", "above zero"),
        ("2026-01-01,2026-01-02,X,long,1,nan,1,0", "finite"),
        ("2026-01-01,2026-01-02,X,long", "too few"),
    ],
)
def test_one_bad_row_stops_the_audit(row, message):
    good = "2026-01-01,2026-01-02,X,long,1,1,1,0"
    with pytest.raises(TradeFileError, match=message) as error:
        report("\n".join([HEADER, good, row]))
    assert "1 of 2" in str(error.value) and "trade 2" in str(error.value)


@pytest.mark.parametrize(
    "text,message",
    [
        (HEADER, "no trades"),
        ("a,b\n1,2", "Missing columns: opened_at"),
        (HEADER + ",commission\n" + "1," * 9, "More than one column"),
        (HEADER + "\n" + "x\n" * 10_001, "more than 10,000"),
    ],
)
def test_unusable_files(text, message):
    with pytest.raises(TradeFileError, match=message):
        report(text)


def test_verdicts():
    noise = [0.01, -0.01, 0.012, -0.012] * 15
    assert report(history([x + 0.01 for x in noise])).verdict == "PROFIT_BEYOND_CHANCE"
    assert report(history(noise)).verdict == "NOT_DISTINGUISHABLE"
    assert report(history([x - 0.01 for x in noise])).verdict == "LOSS_BEYOND_CHANCE"
    assert report(history([0.01] * 29)).verdict == "TOO_FEW_TRADES"
    assert report(history([0.01] * 90, per_day=10)).verdict == "TOO_FEW_TRADES"


def test_copies_of_one_day_are_not_more_evidence():
    rng = random.Random(3)
    days = [rng.gauss(0.002, 0.01) for _ in range(20)]
    copied = [value for value in days for _ in range(20)]
    single, many = report(history(days)), report(history(copied, per_day=20))
    assert many.chancePercent == pytest.approx(single.chancePercent)
    assert many.averageNetLowBps == pytest.approx(single.averageNetLowBps)


def test_luck_is_rarely_called_skill():
    rng = random.Random(5)
    called = sum(
        report(history([rng.gauss(0, 0.01) for _ in range(40)])).verdict != "NOT_DISTINGUISHABLE"
        for _ in range(100)
    )
    assert called <= 10  # 5% expected


def test_warnings():
    lucky = report(history([-0.01] * 40 + [0.9]))
    assert any("best trade" in w for w in lucky.warnings)
    assert any("Almost all trades are long" in w for w in lucky.warnings)
    assert any("Almost every trade wins" in w for w in report(history([0.01] * 40)).warnings)
    ruined = report(history([-0.5] * 30, side="long"), balance=100)
    assert any("reaches zero" in w for w in ruined.warnings)
    assert any("leverage" in w for w in report(history([0.01] * 5), balance=50).warnings)


def test_long_history_keeps_a_bounded_curve_with_the_true_end():
    r = report(history([0.001, -0.0005] * 1500, per_day=10))
    assert len(r.equityCurve) <= 502
    assert r.equityCurve[-1].afterCosts == pytest.approx(r.finalBalance)


def test_endpoint():
    client = TestClient(app)
    body = {"csv": history([0.01, -0.01] * 20), "startingBalance": 1000, "feePercentPerSide": 0}
    response = client.post("/api/trading/trade-audit", json=body)
    assert response.status_code == 200 and response.json()["tradesCount"] == 40
    bad = client.post("/api/trading/trade-audit", json=body | {"csv": "a,b\n1,2"})
    assert bad.status_code == 422 and "Missing columns" in bad.json()["detail"]
    assert client.post("/api/trading/trade-audit", json=body | {"startingBalance": 0}).is_error


def test_paper_run_export_can_be_audited(tmp_path, capsys):
    from tests.test_paper_session import make_candles, trending

    source, out = tmp_path / "in.csv", tmp_path / "out.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["timestamp", "open", "high", "low", "close"])
    for c in make_candles(trending()):
        writer.writerow([c.timestamp.isoformat(), c.open, c.high, c.low, c.close])
    source.write_text(buffer.getvalue())
    run.main(["--strategy", "intraday", "--csv", str(source), "--trades-out", str(out)])
    result = json.loads(capsys.readouterr().out)
    r = report(out.read_text())
    assert r.tradesCount == result["trades"]
    if not result["open_positions"]:
        assert r.finalBalance == pytest.approx(result["balance"], abs=0.01)
