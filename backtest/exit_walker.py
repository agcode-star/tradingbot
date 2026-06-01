"""
Step 3 — candle-walk exit simulator (SL + T1 + forced close).

Given a fired signal and its levels, walk the native 75-min candles forward from
the execution day and decide the outcome. This is intentionally the SIMPLE first
cut; morning ENTER/SKIP/WAIT validation and Group C exits (time-stop / reversal /
trailing) are layered on later.

Model & assumptions (all conservative, all documented so calibration is honest):

  * ENTRY is a breakout stop. The live bot's entry = prior 75-min high + 0.1%
    (BUY) / low - 0.1% (SELL). We "fill" the moment a candle trades through that
    level: BUY -> candle.high >= entry ; SELL -> candle.low <= entry.
    Fill price is the entry LEVEL (if the day gaps past it, real fills are worse;
    noted as a known optimism to revisit with slippage in Step 4).

  * Entry must trigger ON the execution day D. If it never triggers that day, the
    trade is NO_ENTRY (this is a crude stand-in for SKIP; real ENTER/WAIT/SKIP is
    Step 3b).

  * EXIT walk starts at the entry candle and runs forward up to max_hold_days.
    Per candle we check SL first, then T1 (SL-before-T1 tie-break = conservative:
    if a single candle's range covers both levels we assume the loss).

  * If neither SL nor T1 is hit within the horizon, exit at the last in-horizon
    candle close (FORCED_CLOSE).

P&L is reported in POINTS only. Lot size, brokerage, STT and slippage are Step 4.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd


@dataclass
class TradeOutcome:
    entered: bool
    signal: str
    entry: float
    sl: float
    t1: float
    entry_fill_ts: Optional[pd.Timestamp] = None
    exit_ts: Optional[pd.Timestamp] = None
    exit_reason: str = "NO_ENTRY"
    exit_price: Optional[float] = None
    pnl_points: Optional[float] = None
    days_held: Optional[int] = None
    candles_walked: int = 0
    tape: list = field(default_factory=list)  # per-candle decisions for eyeballing


def _window(
    intraday_75: pd.DataFrame,
    execution_date: _dt.date,
    max_hold_days: int,
) -> pd.DataFrame:
    """75-min candles from execution_date through execution_date + max_hold_days."""
    dates = pd.to_datetime(intraday_75["date"])
    last_day = execution_date + _dt.timedelta(days=max_hold_days)
    mask = (dates.dt.date >= execution_date) & (dates.dt.date <= last_day)
    return intraday_75.loc[mask].sort_values("date").reset_index(drop=True)


def simulate_trade(
    intraday_75: pd.DataFrame,
    execution_date: _dt.date,
    signal: str,
    levels: dict,
    max_hold_days: int = 5,
    record_tape: bool = True,
) -> TradeOutcome:
    sig = signal.strip().upper()
    entry = float(levels["entry"])
    sl = float(levels["sl"])
    t1 = float(levels["t1"])

    outcome = TradeOutcome(entered=False, signal=sig, entry=entry, sl=sl, t1=t1)

    walk = _window(intraday_75, execution_date, max_hold_days)
    if walk.empty:
        outcome.exit_reason = "NO_DATA"
        return outcome

    filled = False
    for _, candle in walk.iterrows():
        ts = pd.to_datetime(candle["date"])
        hi = float(candle["high"])
        lo = float(candle["low"])
        cl = float(candle["close"])
        outcome.candles_walked += 1

        # ---- entry (breakout stop) must trigger on execution day D ----
        if not filled:
            if ts.date() != execution_date:
                # day D ended without a trigger
                break
            triggered = hi >= entry if sig == "BUY" else lo <= entry
            if not triggered:
                if record_tape:
                    outcome.tape.append((ts, "wait-entry", hi, lo))
                continue
            filled = True
            just_entered = True
            outcome.entered = True
            outcome.entry_fill_ts = ts
            if record_tape:
                outcome.tape.append((ts, "ENTRY", hi, lo))
            # fall through: same candle may also hit SL/T1
        else:
            just_entered = False

        # ---- exit checks (SL first, then T1) ----
        if sig == "BUY":
            hit_sl = lo <= sl
            hit_t1 = hi >= t1
        else:
            hit_sl = hi >= sl
            hit_t1 = lo <= t1

        if hit_sl:
            outcome.exit_ts = ts
            outcome.exit_reason = "SL_HIT"
            outcome.exit_price = sl
            break
        if hit_t1:
            outcome.exit_ts = ts
            outcome.exit_reason = "T1_HIT"
            outcome.exit_price = t1
            break

        if record_tape and not just_entered:
            outcome.tape.append((ts, "hold", hi, lo))

    # ---- resolve no-exit / no-entry ----
    if not outcome.entered:
        outcome.exit_reason = "NO_ENTRY"
        return outcome

    if outcome.exit_price is None:
        last = walk.iloc[-1]
        outcome.exit_ts = pd.to_datetime(last["date"])
        outcome.exit_reason = "FORCED_CLOSE"
        outcome.exit_price = float(last["close"])

    # ---- P&L (points) ----
    if sig == "BUY":
        outcome.pnl_points = round(outcome.exit_price - entry, 2)
    else:
        outcome.pnl_points = round(entry - outcome.exit_price, 2)

    outcome.days_held = (outcome.exit_ts.date() - execution_date).days
    return outcome
