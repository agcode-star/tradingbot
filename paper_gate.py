"""
PAPER-ONLY rebuild-filter gate.

Logs what the Rebuild-v1 momentum filter WOULD decide for each live trade, so we can
accumulate a forward out-of-sample record (task #12) without changing live behaviour.
NOTHING here affects execution — callers ignore the return value; it only appends to
logs/paper_rebuild_log.csv.

Rebuild-v1 filter (ENTER only if ALL hold; in-sample thresholds — tune later):
  * RSI aligned   : NOT counter-trend (BUY needs daily RSI >= 50, SELL <= 50)
  * trend present : daily ADX(14) from SPOT >= ADX_MIN
  * not too wild  : VIX at open <= VIX_MAX

Each feature degrades gracefully: if it can't be computed it logs UNKNOWN and the gate
fails closed (SKIP) for that row, flagged so it isn't mistaken for a clean signal.
Later, join this log to the realized outcomes (multiday_trade_results) by symbol+date.
"""

from __future__ import annotations

import csv
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

LOGGER = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
SIGNAL_CSV = ROOT / "signal_history.csv"
MARKET_CSV = ROOT / "market_context.csv"
LOG_PATH = ROOT / "logs" / "paper_rebuild_log.csv"

ADX_MIN = 20.0      # in-sample; rebuild v1 turned profitable ~ADX 18-20
VIX_MAX = 18.0      # in-sample; high-VIX days were the big-loss bucket

_LOG_FIELDS = ["logged_at", "execution_date", "symbol", "signal", "live_action",
               "gate_action", "rsi_aligned", "adx", "vix", "reasons"]


def _rsi_aligned(symbol: str, signal: str, execution_date) -> Optional[bool]:
    """From the evening-before scan reason: aligned = NOT counter-trend RSI. None if no scan."""
    try:
        sh = pd.read_csv(SIGNAL_CSV)
    except Exception as exc:
        LOGGER.warning("paper gate: signal_history read failed: %s", exc)
        return None
    sh["date"] = pd.to_datetime(sh["date"], errors="coerce")
    as_of = pd.to_datetime(execution_date)
    sig = str(signal).strip().upper()
    cand = sh[(sh["symbol"].astype(str).str.upper().str.strip() == symbol.upper())
              & (sh["signal"].astype(str).str.upper().str.strip() == sig)
              & (sh["date"] < as_of)]
    if cand.empty:
        return None
    reason = str(cand.loc[cand["date"].idxmax()]["reason"])
    if sig == "BUY":
        return "Daily RSI < 50" not in reason
    if sig == "SELL":
        return "Daily RSI > 50" not in reason
    return None


def _vix_open(execution_date) -> Optional[float]:
    """
    VIX at open. market_context.csv is an EOD job (today's row isn't written until the
    evening), so for the live morning run we fetch VIX directly; the CSV is the fallback
    for past/backfilled dates.
    """
    target = pd.to_datetime(execution_date).normalize()

    # 1) CSV (populated for past dates)
    try:
        mc = pd.read_csv(MARKET_CSV)
        mc["date"] = pd.to_datetime(mc["date"], format="mixed", dayfirst=True)
        row = mc[mc["date"].dt.normalize() == target]
        if not row.empty:
            v = pd.to_numeric(row.iloc[-1]["vix_first_candle"], errors="coerce")
            if pd.notna(v):
                return float(v)
    except Exception as exc:
        LOGGER.warning("paper gate: market_context read failed: %s", exc)

    # 2) live fetch (reuse market_context helpers) — first 15-min INDIA VIX candle
    try:
        from kite_login import get_authenticated_client
        from market_context import (VIX_TOKEN, VIX_SYMBOL,
                                     _fetch_15min_candles, _get_prev_close_and_first_candle)
        client = get_authenticated_client()
        vix_df = _fetch_15min_candles(VIX_TOKEN, VIX_SYMBOL, client, target)
        _, vix_first = _get_prev_close_and_first_candle(vix_df, target)
        return float(vix_first) if vix_first is not None else None
    except Exception as exc:
        LOGGER.warning("paper gate: live VIX fetch failed: %s", exc)
        return None


def _adx(symbol: str, execution_date) -> float:
    try:
        from backtest.features import adx_asof
        return adx_asof(symbol, execution_date, refresh=True)  # fresh spot for live dates
    except Exception as exc:
        LOGGER.warning("paper gate: ADX compute failed for %s: %s", symbol, exc)
        return float("nan")


def evaluate(symbol: str, signal: str, execution_date=None, live_action: str = "") -> dict:
    """Compute the rebuild-v1 decision for one trade and append it to the paper log."""
    execution_date = pd.Timestamp.now().normalize() if execution_date is None \
        else pd.to_datetime(execution_date)

    rsi_aligned = _rsi_aligned(symbol, signal, execution_date)
    adx = _adx(symbol, execution_date)
    vix = _vix_open(execution_date)

    reasons = []
    if rsi_aligned is None:
        reasons.append("RSI unknown")
    elif not rsi_aligned:
        reasons.append("counter-trend RSI")
    if pd.isna(adx):
        reasons.append("ADX unknown")
    elif adx < ADX_MIN:
        reasons.append(f"ADX {adx:.1f}<{ADX_MIN:g}")
    if vix is None:
        reasons.append("VIX unknown")
    elif vix > VIX_MAX:
        reasons.append(f"VIX {vix:.1f}>{VIX_MAX:g}")

    gate_action = "ENTER" if not reasons else "SKIP"
    rec = {
        "logged_at": datetime.now().isoformat(timespec="seconds"),
        "execution_date": pd.to_datetime(execution_date).date().isoformat(),
        "symbol": symbol.upper(), "signal": str(signal).upper(),
        "live_action": live_action, "gate_action": gate_action,
        "rsi_aligned": rsi_aligned,
        "adx": round(adx, 2) if not pd.isna(adx) else "",
        "vix": round(vix, 2) if vix is not None else "",
        "reasons": "; ".join(reasons),
    }
    _append_log(rec)
    return rec


def _append_log(rec: dict) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG_PATH.exists()
    with LOG_PATH.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=_LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerow(rec)
