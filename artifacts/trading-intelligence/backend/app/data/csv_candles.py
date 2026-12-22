"""Load historical OHLC candles from CSV files (offline research only).

Supported layouts, detected from the first line:

- MetaTrader 5 export (History Center / "Export Bars"): tab-separated with a header
  ``<DATE> <TIME> <OPEN> <HIGH> <LOW> <CLOSE> <TICKVOL> <VOL> <SPREAD>``,
  dates like ``2024.01.02`` and times like ``00:15:00``.
- MetaTrader 4 style: no header, ``2024.01.02,00:15,open,high,low,close,volume``.
- Dukascopy web export of candles: ``Gmt time,Open,High,Low,Close,Volume`` with times like
  ``02.01.2024 00:15:00.000``, or a ``Local time`` column that carries ``GMT+0100``.
  Zero-volume flat bars (the closed market) are dropped and counted.
- dukascopy-node (npm) CSV: ``timestamp,open,high,low,close`` with epoch milliseconds.
- Generic: a header with ``timestamp`` (or ``date`` and ``time``) plus ``open,high,low,close``;
  ISO 8601 timestamps.

Delimiters: tab, comma or semicolon. MetaTrader writes timestamps in the broker's server
time; pass ``tz_offset_hours`` (e.g. 2 for UTC+2) to convert them to UTC so sessions are
classified correctly. Rows that fail validation are dropped and counted in the report;
nothing is guessed or filled in.

Bars finer than 15 minutes (M1, M5) can be resampled to 15m with ``resample_to_15m``.
"""

import csv
import io
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from app.domain.schemas import MarketCandle

FIFTEEN_MINUTES = timedelta(minutes=15)
_DATE_FORMATS = ("%Y.%m.%d", "%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y")
_TIME_FORMATS = ("%H:%M:%S", "%H:%M", "%H:%M:%S.%f")
_GMT_SUFFIX = re.compile(r"\s*GMT([+-])(\d{2}):?(\d{2})$", re.IGNORECASE)


class CsvFormatError(ValueError):
    """The file's layout could not be recognised; no rows were read."""


@dataclass
class LoadReport:
    path: str
    layout: str
    rows_read: int = 0
    rows_loaded: int = 0
    rejected: Counter = field(default_factory=Counter)
    duplicates: int = 0
    first: datetime | None = None
    last: datetime | None = None
    detected_interval: timedelta | None = None
    resampled: bool = False

    def summary(self) -> dict:
        return {
            "path": self.path,
            "layout": self.layout,
            "rowsRead": self.rows_read,
            "rowsLoaded": self.rows_loaded,
            "rejected": dict(self.rejected),
            "duplicates": self.duplicates,
            "first": self.first.isoformat() if self.first else None,
            "last": self.last.isoformat() if self.last else None,
            "detectedInterval": str(self.detected_interval) if self.detected_interval else None,
            "resampledTo15m": self.resampled,
        }


def _parse_date(text: str) -> datetime:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
    raise ValueError(f"unrecognised date '{text}'")


def _parse_time(text: str) -> timedelta:
    for fmt in _TIME_FORMATS:
        try:
            t = datetime.strptime(text.strip(), fmt)
            return timedelta(hours=t.hour, minutes=t.minute, seconds=t.second)
        except ValueError:
            continue
    raise ValueError(f"unrecognised time '{text}'")


def _parse_iso(text: str) -> datetime:
    value = text.strip().replace("Z", "+00:00")
    if value.isdigit() and len(value) == 13:  # epoch milliseconds, always UTC
        return datetime.fromtimestamp(int(value) / 1000, UTC)
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        # "2024.01.02 00:15:00" style in a single column.
        if " " in value:
            date_part, time_part = value.split(" ", 1)
            return _parse_date(date_part) + _parse_time(time_part)
        raise


def _parse_dukascopy(text: str, column: str) -> datetime:
    """Always returns an aware datetime: these exports state their own time zone."""
    value, zone = text.strip(), UTC
    suffix = _GMT_SUFFIX.search(value)
    if suffix:
        sign = 1 if suffix[1] == "+" else -1
        zone = timezone(sign * timedelta(hours=int(suffix[2]), minutes=int(suffix[3])))
        value = value[: suffix.start()]
    elif column == "local time":
        raise ValueError("local time without a GMT offset")
    return _parse_iso(value).replace(tzinfo=zone)


def _normalise_header(cell: str) -> str:
    return cell.strip().strip("<>").strip().lower()


def _sniff_delimiter(first_line: str) -> str:
    counts = {d: first_line.count(d) for d in ("\t", ",", ";")}
    delimiter = max(counts, key=counts.get)
    if counts[delimiter] == 0:
        raise CsvFormatError("No tab, comma or semicolon delimiter found in the first line.")
    return delimiter


def _validate(o: float, h: float, lo: float, c: float) -> str | None:
    if min(o, h, lo, c) <= 0:
        return "non_positive_price"
    if h < max(o, c) or lo > min(o, c) or h < lo:
        return "inconsistent_ohlc"
    return None


def parse_csv(
    text: str, tz_offset_hours: float = 0.0, source: str = "<text>"
) -> tuple[list[MarketCandle], LoadReport]:
    lines = text.lstrip("\ufeff").splitlines()
    lines = [line for line in lines if line.strip()]
    if not lines:
        raise CsvFormatError("The file is empty.")
    delimiter = _sniff_delimiter(lines[0])
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
    header = [_normalise_header(c) for c in rows[0]]

    offset = timedelta(hours=tz_offset_hours)
    if {"open", "high", "low", "close"} <= set(header):
        body = rows[1:]
        col = {name: header.index(name) for name in ("open", "high", "low", "close")}
        if "date" in header and "time" in header:
            layout = "mt5" if rows[0][0].strip().startswith("<") else "date_time_header"
            d_i, t_i = header.index("date"), header.index("time")

            def when(row: list[str]) -> datetime:
                return _parse_date(row[d_i]) + _parse_time(row[t_i])
        elif duka := next((n for n in ("gmt time", "local time") if n in header), None):
            layout = "dukascopy"
            duka_i = header.index(duka)

            def when(row: list[str]) -> datetime:
                return _parse_dukascopy(row[duka_i], duka)
        else:
            ts_name = next(
                (n for n in ("timestamp", "datetime", "time", "date") if n in header), None
            )
            if ts_name is None:
                raise CsvFormatError(
                    "Header has prices but no recognised time column. "
                    "For Dukascopy, export with GMT (UTC) time."
                )
            layout = "generic"
            ts_i = header.index(ts_name)

            def when(row: list[str]) -> datetime:
                return _parse_iso(row[ts_i])
    elif any(n.startswith("ask") for n in header) and any(n.startswith("bid") for n in header):
        raise CsvFormatError("This is a tick file; export 15-minute (or 1-minute) candles instead.")
    else:
        # Headerless MT4 style: date, time, open, high, low, close[, volume]
        try:
            _parse_date(rows[0][0])
            _parse_time(rows[0][1])
            float(rows[0][2])
        except (ValueError, IndexError) as error:
            raise CsvFormatError(
                "Unrecognised layout: expected an MT5 export, an MT4-style "
                "date,time,open,high,low,close file, or a header with "
                "timestamp,open,high,low,close."
            ) from error
        layout = "mt4"
        body = rows
        col = {"open": 2, "high": 3, "low": 4, "close": 5}

        def when(row: list[str]) -> datetime:
            return _parse_date(row[0]) + _parse_time(row[1])

    volume_i = header.index("volume") if layout == "dukascopy" and "volume" in header else None
    report = LoadReport(path=source, layout=layout)
    by_ts: dict[datetime, MarketCandle] = {}
    for row in body:
        report.rows_read += 1
        try:
            ts = when(row)
            o, h, lo, c = (float(row[col[k]]) for k in ("open", "high", "low", "close"))
            closed_market = volume_i is not None and float(row[volume_i]) == 0 and o == h == lo == c
        except (ValueError, IndexError):
            report.rejected["unparseable"] += 1
            continue
        if closed_market:
            report.rejected["closed_market_flat"] += 1
            continue
        reason = _validate(o, h, lo, c)
        if reason:
            report.rejected[reason] += 1
            continue
        if ts.tzinfo is None:
            ts = (ts - offset).replace(tzinfo=UTC)
        else:
            ts = ts.astimezone(UTC)
        if ts in by_ts:
            report.duplicates += 1
            continue
        by_ts[ts] = MarketCandle(timestamp=ts, open=o, high=h, low=lo, close=c)

    candles = [by_ts[t] for t in sorted(by_ts)]
    report.rows_loaded = len(candles)
    if candles:
        report.first, report.last = candles[0].timestamp, candles[-1].timestamp
        report.detected_interval = detect_interval(candles)
    return candles, report


def detect_interval(candles: list[MarketCandle]) -> timedelta | None:
    """The most common step between consecutive bars."""
    steps = Counter(b.timestamp - a.timestamp for a, b in zip(candles, candles[1:], strict=False))
    return steps.most_common(1)[0][0] if steps else None


def resample_to_15m(candles: Iterable[MarketCandle]) -> list[MarketCandle]:
    """Aggregate finer bars (M1, M5) into 15m bars aligned to :00, :15, :30, :45."""
    buckets: dict[datetime, list[MarketCandle]] = {}
    for c in candles:
        ts = c.timestamp
        start = ts.replace(minute=ts.minute - ts.minute % 15, second=0, microsecond=0)
        buckets.setdefault(start, []).append(c)
    out = []
    for start in sorted(buckets):
        group = buckets[start]
        out.append(
            MarketCandle(
                timestamp=start,
                open=group[0].open,
                high=max(c.high for c in group),
                low=min(c.low for c in group),
                close=group[-1].close,
            )
        )
    return out


def _decode(raw: bytes) -> str:
    """UTF-8 or UTF-16: some MetaTrader exports are written as UTF-16 with a BOM."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if b"\x00" in raw[:200]:
        # UTF-16 without a BOM: ASCII text has a zero byte after (LE) or before (BE) each char.
        return raw.decode("utf-16-le" if raw[1:2] == b"\x00" else "utf-16-be")
    return raw.decode("utf-8-sig", errors="replace")


def load_csv(
    path: str | Path,
    tz_offset_hours: float = 0.0,
    start: datetime | None = None,
    end: datetime | None = None,
) -> tuple[list[MarketCandle], LoadReport]:
    """Load a CSV file into 15m candles, optionally clipped to [start, end)."""
    path = Path(path)
    text = _decode(path.read_bytes())
    candles, report = parse_csv(text, tz_offset_hours, source=str(path))
    interval = report.detected_interval
    if interval is not None and interval < FIFTEEN_MINUTES:
        if FIFTEEN_MINUTES % interval:
            raise CsvFormatError(f"Bars every {interval} cannot be resampled to 15 minutes.")
        candles = resample_to_15m(candles)
        report.resampled = True
    elif interval is not None and interval > FIFTEEN_MINUTES:
        raise CsvFormatError(
            f"Bars are {interval} apart; the pipeline needs 15-minute (M15) or finer data."
        )
    if start is not None:
        candles = [c for c in candles if c.timestamp >= start]
    if end is not None:
        candles = [c for c in candles if c.timestamp < end]
    report.rows_loaded = len(candles)
    if candles:
        report.first, report.last = candles[0].timestamp, candles[-1].timestamp
    return candles, report


class CsvCandleSource:
    """CandleSource port backed by CSV files: ``{directory}/{SYMBOL}.csv``."""

    def __init__(self, directory: str | Path, tz_offset_hours: float = 0.0) -> None:
        self.directory = Path(directory)
        self.tz_offset_hours = tz_offset_hours
        self._cache: dict[str, list[MarketCandle]] = {}

    def get_candles(self, symbol: str, count: int) -> list[MarketCandle]:
        key = symbol.upper()
        if key not in self._cache:
            path = self.directory / f"{key}.csv"
            if not path.exists():
                raise KeyError(symbol)
            self._cache[key], _ = load_csv(path, self.tz_offset_hours)
        return self._cache[key][-count:]
