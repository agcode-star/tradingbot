"""
Point-in-time signal features for strategy refinement.

New momentum-regime features the live signal never computed, derived causally from
the cached daily candles. Same no-look-ahead discipline as the backtester: only
candles dated strictly before the execution date are used (slice_as_of).

adx_asof: daily ADX(14) — trend-strength. A momentum entry should only fire when a
trend actually exists; ADX is the standard gauge (commonly >20/25 = trending).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from ta.trend import ADXIndicator

from backtest.point_in_time import slice_as_of

LOGGER = logging.getLogger(__name__)
CACHE_DIR = Path(__file__).resolve().parent / "cache"
SPOT_DAYS = 400  # ~1.5y cash history — plenty for a stable ADX at any May date

_ADX_CACHE: dict[tuple, float] = {}


def load_spot_daily(symbol: str, days: int = SPOT_DAYS, refresh: bool = False) -> pd.DataFrame:
    """
    NSE CASH (spot) daily candles — long history, unlike the ~40-row futures daily.

    The live fetch_historical_data always resolves to the active FUTURES contract
    (short-lived), which starves ADX early-cycle. Here we resolve the cash token
    directly (get_instrument_token on a non-FUT symbol -> NSE) and cache to disk.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{symbol.strip().upper()}_spotday_{days}d.csv"
    if path.exists() and not refresh:
        df = pd.read_csv(path)
        df["date"] = pd.to_datetime(df["date"], utc=False)
        return df

    from kite_login import get_authenticated_client
    from fetch_data import get_instrument_token

    client = get_authenticated_client()
    token = get_instrument_token(symbol)        # non-FUT -> NSE cash token
    to = date.today()
    frm = to - timedelta(days=days)
    rows = client.historical_data(token, frm, to, "day")
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError(f"{symbol}: empty spot daily")
    df = df[["date", "open", "high", "low", "close", "volume"]].copy()
    df.to_csv(path, index=False)
    LOGGER.info("Cached spot daily %s rows -> %s", len(df), path.name)
    df["date"] = pd.to_datetime(df["date"], utc=False)
    return df


def adx_asof(symbol: str, execution_date, window: int = 14, refresh: bool = False) -> float:
    """
    Daily ADX(window) from SPOT data, using only candles strictly before execution_date.

    refresh=True re-fetches spot daily (for live/forward dates beyond the cached window)
    and bypasses the in-memory cache.
    """
    as_of = pd.to_datetime(execution_date).date()  # normalize Timestamp/str/date -> date
    key = (symbol.upper(), as_of, window)
    if key in _ADX_CACHE and not refresh:
        return _ADX_CACHE[key]

    try:
        daily = load_spot_daily(symbol, refresh=refresh)
    except Exception as exc:
        LOGGER.warning("%s: spot daily load failed: %s", symbol, exc)
        _ADX_CACHE[key] = float("nan")
        return float("nan")

    hist = slice_as_of(daily, as_of)
    if len(hist) < 2 * window:
        val = float("nan")
    else:
        adx = ADXIndicator(high=hist["high"], low=hist["low"], close=hist["close"],
                           window=window, fillna=False)
        series = adx.adx().dropna()
        val = float(series.iloc[-1]) if len(series) else float("nan")
    _ADX_CACHE[key] = val
    return val
