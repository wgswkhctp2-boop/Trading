class MarketDataUnavailable(RuntimeError):
    """Live prices could not be trusted. Callers must not substitute simulated prices."""
