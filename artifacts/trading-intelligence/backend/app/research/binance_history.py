"""BTC/USDT candles and funding rates from Binance's public archive (offline research only).

Monthly files are kept in data/binance/, which is not committed. Each download is checked
against the SHA-256 the archive publishes. BTC/USDT stands in for BTC/USD: Gemini's public API
only goes back about two weeks for 15m candles.
"""

import csv
import hashlib
import io
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.domain.schemas import MarketCandle

ARCHIVE = "https://data.binance.vision"
CACHE = Path("data/binance")
SYMBOL = "BTCUSDT"


def months(first: date, last: date) -> list[str]:
    count = (last.year - first.year) * 12 + last.month - first.month + 1
    index = first.year * 12 + first.month - 1
    return [f"{i // 12}-{i % 12 + 1:02d}" for i in range(index, index + count)]


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def _file(folder: str, name: str) -> bytes:
    path = CACHE / name
    if path.exists():
        return path.read_bytes()
    url = f"{ARCHIVE}/data/{folder}/{name}"
    body, checksum = _get(url), _get(url + ".CHECKSUM").decode().split()[0]
    if hashlib.sha256(body).hexdigest() != checksum:
        raise RuntimeError(f"{name}: checksum mismatch")
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return body


def parse(archive: bytes) -> list[MarketCandle]:
    out = []
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for row in csv.reader(io.StringIO(z.read(z.namelist()[0]).decode())):
            if not row[0].isdigit():
                continue  # header
            stamp = int(row[0])
            # Milliseconds until the end of 2024, microseconds since.
            seconds = stamp / 1e6 if stamp > 10**14 else stamp / 1e3
            o, h, lo, c = map(float, row[1:5])
            out.append(
                MarketCandle(
                    timestamp=datetime.fromtimestamp(seconds, UTC), open=o, high=h, low=lo, close=c
                )
            )
    return out


def load(interval: str, first: date, last: date, symbol: str = SYMBOL) -> list[MarketCandle]:
    """All candles from the month of ``first`` to the month of ``last``, oldest first."""
    folder = f"spot/monthly/klines/{symbol}/{interval}"
    with ThreadPoolExecutor(6) as pool:
        files = pool.map(
            lambda m: _file(folder, f"{symbol}-{interval}-{m}.zip"), months(first, last)
        )
        by_ts = {c.timestamp: c for body in files for c in parse(body)}
    return [by_ts[ts] for ts in sorted(by_ts)]


def load_days(first: date, last: date, symbol: str = SYMBOL) -> list[MarketCandle]:
    """Daily candles from the daily files, which appear sooner than the monthly ones."""
    folder = f"spot/daily/klines/{symbol}/1d"
    names = [f"{symbol}-1d-{first + timedelta(days=i)}.zip" for i in range((last - first).days + 1)]
    with ThreadPoolExecutor(6) as pool:
        return [c for body in pool.map(lambda n: _file(folder, n), names) for c in parse(body)]


def parse_funding(archive: bytes) -> list[tuple[datetime, float]]:
    """(settlement time, rate) pairs; 0.0001 means longs paid shorts 0.01%."""
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        rows = csv.reader(io.StringIO(z.read(z.namelist()[0]).decode()))
        return [
            (datetime.fromtimestamp(int(row[0]) / 1e3, UTC), float(row[2]))
            for row in rows
            if row[0].isdigit()
        ]


def load_funding(first: date, last: date) -> list[tuple[datetime, float]]:
    """Perpetual futures funding, oldest first. The archive starts in January 2020."""
    folder = f"futures/um/monthly/fundingRate/{SYMBOL}"
    with ThreadPoolExecutor(6) as pool:
        files = pool.map(
            lambda m: _file(folder, f"{SYMBOL}-fundingRate-{m}.zip"), months(first, last)
        )
        return sorted({row for body in files for row in parse_funding(body)})
