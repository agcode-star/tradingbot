"""
Point-in-time evaluation — the discipline core of the backtester.

The live bot SCANS on the evening of day D-1 and EXECUTES on the morning of D.
So a signal "for" execution date D may only use candles whose IST trading date
is strictly BEFORE D. This module enforces that with a hard guarantee, then runs
the exact live pipeline:

    slice  ->  apply_all_indicators  ->  generate_trade_signal  ->  calculate_trade_levels

Indicators are recomputed ON THE SLICE (not on the full series then sliced). All of
the indicators here are causal (RSI/EMA via ewm, Ichimoku via backward rolling
max/min, Chikou via close.shift(+26)), so this is correct either way — but
recomputing on the slice makes the no-look-ahead property structural rather than
something we have to trust.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from typing import Optional

import pandas as pd

from indicators import apply_all_indicators
from strategy import generate_trade_signal
from trade_levels import calculate_trade_levels, TradeLevelsError


class LookAheadError(AssertionError):
    """Raised if a slice contains any candle dated on/after the as-of date."""


def slice_as_of(df: pd.DataFrame, as_of_date: _dt.date) -> pd.DataFrame:
    """
    Keep only candles whose IST trading date is strictly before `as_of_date`.

    Using the calendar date (not a timestamp) excludes the ENTIRE execution day D
    for both daily and intraday frames — including day D's daily candle, whose OHLC
    would otherwise leak the very outcome we are trying to predict.
    """
    if "date" not in df.columns:
        raise ValueError("DataFrame must contain a 'date' column.")

    dates = pd.to_datetime(df["date"])
    mask = dates.dt.date < as_of_date
    sliced = df.loc[mask].sort_values("date").reset_index(drop=True)

    if not sliced.empty:
        max_date = pd.to_datetime(sliced["date"]).dt.date.max()
        if not (max_date < as_of_date):
            raise LookAheadError(
                f"Look-ahead leak: slice max date {max_date} >= as_of {as_of_date}"
            )
    return sliced


@dataclass
class PointInTimeResult:
    as_of_date: _dt.date
    daily_candles: int
    intraday_candles: int
    last_daily_ts: Optional[pd.Timestamp]
    last_intraday_ts: Optional[pd.Timestamp]
    first_excluded_ts: Optional[pd.Timestamp]
    signal: str
    setup_grade: str
    reason: str
    levels: Optional[dict]
    levels_error: Optional[str]


def evaluate_as_of(
    daily_df: pd.DataFrame,
    intraday_df: pd.DataFrame,
    as_of_date: _dt.date,
) -> PointInTimeResult:
    """
    Reproduce the evening-before-D scan for one symbol using only data < D.
    Runs the real signal engine and, on BUY/SELL, the real trade-level math.
    """
    daily_slice = slice_as_of(daily_df, as_of_date)
    intraday_slice = slice_as_of(intraday_df, as_of_date)

    # What we deliberately did NOT look at — proves the cut visually.
    intraday_all = pd.to_datetime(intraday_df["date"])
    excluded = intraday_all[intraday_all.dt.date >= as_of_date]
    first_excluded = excluded.min() if not excluded.empty else None

    daily_ind = apply_all_indicators(daily_slice)
    intraday_ind = apply_all_indicators(intraday_slice)

    decision = generate_trade_signal(daily_ind, intraday_ind)

    levels: Optional[dict] = None
    levels_error: Optional[str] = None
    if decision["signal"] in ("BUY", "SELL"):
        try:
            levels = calculate_trade_levels(intraday_ind, decision["signal"])
        except TradeLevelsError as exc:
            levels_error = str(exc)

    return PointInTimeResult(
        as_of_date=as_of_date,
        daily_candles=len(daily_slice),
        intraday_candles=len(intraday_slice),
        last_daily_ts=(pd.to_datetime(daily_slice["date"]).max() if len(daily_slice) else None),
        last_intraday_ts=(pd.to_datetime(intraday_slice["date"]).max() if len(intraday_slice) else None),
        first_excluded_ts=first_excluded,
        signal=decision["signal"],
        setup_grade=decision.get("setup_grade", ""),
        reason=decision.get("reason", ""),
        levels=levels,
        levels_error=levels_error,
    )
