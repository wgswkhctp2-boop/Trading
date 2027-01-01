"""Check the Capital.com demo connection: log in, read EURUSD candles, print the newest one.

    python -m app.research.check_capital

Read-only. Prints prices and a data-quality verdict, never credentials.
"""

from datetime import UTC, datetime

from app.analytics.context import assess
from app.connectors.capital_com import CapitalComCandleSource
from app.core.settings import settings
from app.domain.ports import MarketDataUnavailable


def main() -> int:
    if settings.market_data_source != "capital":
        print("MARKET_DATA_SOURCE is not 'capital'; nothing to check.")
        return 1
    source = CapitalComCandleSource(
        settings.capital_api_key, settings.capital_identifier, settings.capital_api_password
    )
    try:
        candles = source.get_candles("EURUSD", 300)
    except MarketDataUnavailable as error:
        print(f"FAILED: {error}")
        return 1
    last = candles[-1]
    quality = assess(candles, datetime.now(UTC), "fx")
    print(f"OK: {len(candles)} candles, newest {last.timestamp.isoformat()} close {last.close}")
    print(f"Data quality: {quality.data_quality} ({quality.quality_note})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
