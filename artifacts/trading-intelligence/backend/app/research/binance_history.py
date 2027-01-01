"""BTC/USDT candles from Binance's public archive (offline research only).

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
from datetime import UTC, date, datetime
from pathlib import Path

from app.domain.schemas import MarketCandle

# The S3 bucket behind https://data.binance.vision
ARCHIVE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
CACHE = Path("data/binance")
SYMBOL = "BTCUSDT"


def months(first: date, last: date) -> list[str]:
    count = (last.year - first.year) * 12 + last.month - first.month + 1
    index = first.year * 12 + first.month - 1
    return [f"{i // 12}-{i % 12 + 1:02d}" for i in range(index, index + count)]


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def _month_file(interval: str, month: str) -> bytes:
    name = f"{SYMBOL}-{interval}-{month}.zip"
    path = CACHE / name
    if path.exists():
        return path.read_bytes()
    url = f"{ARCHIVE}/data/spot/monthly/klines/{SYMBOL}/{interval}/{name}"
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


def load(interval: str, first: date, last: date) -> list[MarketCandle]:
    """All candles from the month of ``first`` to the month of ``last``, oldest first."""
    with ThreadPoolExecutor(6) as pool:
        files = pool.map(lambda m: _month_file(interval, m), months(first, last))
        by_ts = {c.timestamp: c for body in files for c in parse(body)}
    return [by_ts[ts] for ts in sorted(by_ts)]
