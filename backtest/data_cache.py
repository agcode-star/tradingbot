"""
One-time historical data cache for backtesting.

Backtests must NOT hit Kite repeatedly. We pull each (symbol, interval, days)
window once via the live `fetch_historical_data` and persist it to a local CSV.
Subsequent runs load from disk.

NOTE: `fetch_historical_data` resolves the *currently active* futures contract
(get_active_future_symbol) and fetches relative to `datetime.now()`. That is fine
for building a cache today, but it is also the seam where the real backtester will
later need point-in-time contract selection (the then-active future per date).
For Step 2 we only need a clean, reusable candle window to exercise the slicer.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from fetch_data import fetch_historical_data

LOGGER = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent / "cache"


def _cache_path(symbol: str, interval: str, days: int) -> Path:
    safe_symbol = symbol.strip().upper().replace("/", "_")
    return CACHE_DIR / f"{safe_symbol}_{interval}_{days}d.csv"


def load_or_fetch(
    symbol: str,
    interval: str,
    days: int,
    refresh: bool = False,
) -> pd.DataFrame:
    """
    Return a candle DataFrame for (symbol, interval, days), fetching from Kite
    only if the local cache is missing or `refresh=True`.

    Columns: date, open, high, low, close, volume. `date` is tz-aware (IST).
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(symbol, interval, days)

    if path.exists() and not refresh:
        LOGGER.info("Cache hit: %s", path.name)
        frame = pd.read_csv(path)
        frame["date"] = pd.to_datetime(frame["date"], utc=False)
        return frame

    LOGGER.info("Cache miss: fetching %s %s (%sd) from Kite", symbol, interval, days)
    frame = fetch_historical_data(symbol=symbol, interval=interval, days=days)
    frame.to_csv(path, index=False)
    LOGGER.info("Cached %s rows -> %s", len(frame), path.name)
    return frame
