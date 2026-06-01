"""
Step 3c — point-in-time Group A market-bias gate.

Reproduces the live bias gate (utils/market_bias) as-of an execution date, so the
backtester can suppress the same counter-trend signals the live bot blocks at 9:15.

Discipline: we REUSE the live PURE functions verbatim — _classify_bias,
_apply_gap_override, should_filter_signal, STOCK_INDEX_MAP, BIAS_LEVELS — and only
re-implement the data-fetch layer (get_index_bias / get_market_biases) point-in-time.
The no-look-ahead property is structural: the index history is cut with the same
slice_as_of guard used everywhere else.

Two deliberate, documented departures from the live path:

  * A4 PCR tiebreaker is OMITTED. It needs live option-chain OI (put/call), which
    cannot be reconstructed historically. Effect: a NIFTY-NEUTRAL day that live would
    have nudged BULLISH/BEARISH via PCR stays NEUTRAL here (i.e. NO filtering). This
    is conservative — it can only let MORE signals through than live, never fewer.

  * The "current" (forming) 9:15 candle is synthesised from day D's OPEN only. The
    open is genuinely known at execution time (it is the first print of the day), so
    this is causal; the rest of day D's first 75-min candle (its high/low/close) is
    NOT used. price-vs-cloud is therefore evaluated at the open, and the gap override
    uses (openD - closeD-1)/closeD-1 — exactly the inputs live has at 9:15.
"""

from __future__ import annotations

import datetime as _dt
import logging
from typing import Callable, Optional

import pandas as pd

from backtest.data_cache import load_or_fetch
from backtest.point_in_time import slice_as_of
from indicators import apply_all_indicators
from utils.market_bias import (
    BIAS_LEVELS,            # noqa: F401  (re-exported for callers/tests)
    STOCK_INDEX_MAP,
    _apply_gap_override,
    _classify_bias,
    should_filter_signal,
)

LOGGER = logging.getLogger(__name__)

I75_DAYS = 60


def parent_index(symbol: str) -> str:
    """Stock -> parent index, matching the live A3 map (default NIFTY)."""
    return STOCK_INDEX_MAP.get(symbol.strip().upper(), "NIFTY")


def get_index_bias_as_of(
    index_name: str,
    execution_date: _dt.date,
    df75: Optional[pd.DataFrame] = None,
) -> tuple[str, float]:
    """
    Classify an index's 75-min Ichimoku bias as it would have read at ~9:15 on
    `execution_date`, then apply the gap override. Returns (bias, open_price).

    Mirrors live get_index_bias: completed candle drives TK/chikou/cloud, the
    forming 9:15 candle (here: day-D open) drives price-vs-cloud and the gap.
    """
    if df75 is None:
        df75 = load_or_fetch(index_name, "75minute", I75_DAYS)

    hist = slice_as_of(df75, execution_date)   # strictly before D — structural guard
    if len(hist) < 3:
        LOGGER.warning("%s: insufficient PIT 75-min data (<3) for bias", index_name)
        return "NEUTRAL", 0.0

    completed = apply_all_indicators(hist).iloc[-1]   # last completed candle (D-1)
    prev_close = float(completed["close"])

    # day-D open: the single value legitimately known at 9:15 (causal peek).
    d = pd.to_datetime(df75["date"])
    day_d = df75.loc[d.dt.date == execution_date].sort_values("date")
    if not day_d.empty:
        open_price = float(day_d.iloc[0]["open"])
    else:
        open_price = prev_close   # no day-D candle cached -> no gap, price = prev close

    current = pd.Series({"open": open_price, "close": open_price})
    bias = _classify_bias(completed, current)

    gap_pct = (open_price - prev_close) / prev_close if prev_close else 0.0
    bias = _apply_gap_override(bias, gap_pct)

    LOGGER.info("%s @ %s: bias=%s gap=%.3f%%", index_name, execution_date, bias, gap_pct * 100)
    return bias, open_price


def get_biases_as_of(
    execution_date: _dt.date,
    indices: list[str],
) -> dict[str, str]:
    """
    {index: bias} as-of `execution_date` for the requested indices only.

    NOTE: A4 PCR tiebreaker intentionally omitted (no historical option OI) — see
    module docstring. NIFTY-NEUTRAL therefore stays NEUTRAL.
    """
    biases: dict[str, str] = {}
    for idx in indices:
        try:
            bias, _ = get_index_bias_as_of(idx, execution_date)
        except Exception as exc:   # match live: any failure defaults to NEUTRAL
            LOGGER.warning("%s: PIT bias failed -> NEUTRAL: %s", idx, exc)
            bias = "NEUTRAL"
        biases[idx] = bias
    return biases


def bias_skip_hook(
    symbol: str,
    signal: str,
    grade: str,
    biases: dict[str, str],
) -> Callable[[], Optional[str]]:
    """
    Build the `bias_skip` callable for simulate_trade_full from PRECOMPUTED biases.

    Returns a reason string (truthy -> SKIP) when the live gate would suppress this
    signal, else None. Uses the live should_filter_signal verbatim.
    """
    parent = parent_index(symbol)

    def _hook() -> Optional[str]:
        if should_filter_signal(symbol, signal, grade, biases):
            return f"bias gate: {parent}={biases.get(parent, 'NEUTRAL')} blocks grade-{grade} {signal}"
        return None

    return _hook
