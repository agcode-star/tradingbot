"""
Step 3b — full-fidelity trade simulation: morning ENTER/SKIP/WAIT + Group C exits.

This supersedes the Step-3 SL/T1-only walker (exit_walker.py) with behaviour that
mirrors the live pipeline:

  morning_execution.validate_and_act + entry_validator.validate_entry
      -> decision price = live ~9:30 price (proxy: first 15-min candle close of D)
      -> ENTER  : fill at decision price
      -> SKIP   : no trade (gap / RR<1.5 / near-target / near-SL)
      -> WAIT   : monitor 09:20-10:15 for a breakout (rr>=1.2); else SKIPPED

  multiday_tracker.run_multiday_tracker (walks 15-MIN candles):
      C1 time-stop : day 0, first complete 75-min block after entry closes against
                     signal AND entry  -> TIME_STOP   (reuses live _check_time_stop)
      C3 trailing  : once running price reaches 50% of the way to T1, SL -> entry
      SL / T1      : SL checked before T1 each candle
      C2 reversal  : day>=1, no exit, Ichimoku reversal on completed 75-min candle
      5-day force  : EOD_CLOSE at 3PM on the 5th business day

NOT yet included (by design — Step 3c): the Group A market-bias gate
(should_filter_signal), which needs point-in-time index data. A `bias_skip`
hook is left so it can be plugged in without touching this logic.

Costs / lot size / slippage are Step 4 — P&L here is POINTS only.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Callable, Optional

import pandas as pd

from entry_validator import validate_entry
from indicators import apply_all_indicators
from multiday_tracker import _check_time_stop  # reuse live C1 logic verbatim

from config import WAIT_MONITOR_START, WAIT_MONITOR_END

MAX_HOLD_DAYS = 5
CANDLE_3PM = _dt.time(15, 0)
WAIT_RR_MIN = 1.2


@dataclass
class SimResult:
    execution_date: _dt.date
    signal: str
    entry: float
    decision_price: Optional[float] = None
    action: str = ""          # ENTER / SKIP / WAIT
    action_reason: str = ""
    entered: bool = False
    execution_price: Optional[float] = None
    execution_time: Optional[pd.Timestamp] = None
    sl: Optional[float] = None
    t1: Optional[float] = None
    exit_reason: str = ""      # SL_HIT/T1_HIT/TIME_STOP/REVERSAL/EOD_CLOSE/SKIPPED/NO_ENTRY
    exit_price: Optional[float] = None
    exit_time: Optional[pd.Timestamp] = None
    days_held: Optional[int] = None
    pnl_points: Optional[float] = None
    trailed_to_breakeven: bool = False
    tape: list = field(default_factory=list)


def _day_slice(df: pd.DataFrame, day: _dt.date) -> pd.DataFrame:
    d = pd.to_datetime(df["date"])
    return df.loc[d.dt.date == day].sort_values("date").reset_index(drop=True)


def _recalc_rr(signal: str, price: float, sl: float, t1: float) -> float:
    if signal == "BUY":
        risk, reward = price - sl, t1 - price
    else:
        risk, reward = sl - price, price - t1
    return (reward / risk) if risk > 0 else 0.0


def _reversal_as_of(i75: pd.DataFrame, day: _dt.date, signal: str) -> bool:
    """C2 point-in-time: mirror live _check_reversal but on cached 75-min up to `day`."""
    d = pd.to_datetime(i75["date"])
    upto = i75.loc[d.dt.date <= day]
    if len(upto) < 3:
        return False
    ind = apply_all_indicators(upto)
    row = ind.iloc[-2]  # completed candle (live uses iloc[-2])
    vals = [row.get(k) for k in
            ("senkou_span_a", "senkou_span_b", "tenkan_sen", "kijun_sen", "rsi", "close")]
    if any(pd.isna(v) for v in vals):
        return False
    span_a, span_b, tenkan, kijun, rsi, close = vals
    cloud_top, cloud_bottom = max(span_a, span_b), min(span_a, span_b)
    if signal == "SELL":
        return (close > cloud_bottom) or (tenkan > kijun and rsi > 50)
    return (close < cloud_top) or (tenkan < kijun and rsi < 50)


def simulate_trade_full(
    daily: pd.DataFrame,
    i75: pd.DataFrame,
    i15: pd.DataFrame,
    execution_date: _dt.date,
    signal: str,
    levels: dict,
    max_hold_days: int = MAX_HOLD_DAYS,
    bias_skip: Optional[Callable[[], Optional[str]]] = None,
) -> SimResult:
    sig = signal.strip().upper()
    entry = float(levels["entry"])
    sl = float(levels["sl"])
    t1 = float(levels["t1"])
    res = SimResult(execution_date=execution_date, signal=sig, entry=entry, sl=sl, t1=t1)

    # ---- optional Group A bias gate (Step 3c hook) ----
    if bias_skip is not None:
        reason = bias_skip()
        if reason:
            res.action, res.action_reason, res.exit_reason = "SKIP", reason, "SKIPPED"
            return res

    day0 = _day_slice(i15, execution_date)
    if day0.empty:
        res.exit_reason = "NO_DATA"
        return res

    # ---- morning decision (live get_live_price ~ first 15-min close) ----
    decision_price = float(day0.iloc[0]["close"])
    res.decision_price = decision_price
    decision = validate_entry(signal=sig, entry=entry, sl=sl, t1=t1, open_price=decision_price)
    res.action, res.action_reason = decision["action"], decision["reason"]

    execution_time: Optional[pd.Timestamp] = None
    if res.action == "SKIP":
        res.exit_reason = "SKIPPED"
        return res

    if res.action == "ENTER":
        res.entered = True
        res.execution_price = decision_price
        execution_time = pd.to_datetime(day0.iloc[0]["date"])

    elif res.action == "WAIT":
        # monitor 09:20-10:15 for a breakout with rr >= 1.2.
        # FILL FIDELITY: live monitor_wait_trades fills at the triggering candle's
        # HIGH (BUY) / LOW (SELL) — NOT the entry level — and re-checks RR at that
        # fill price. We mirror that exactly so Step 5 reproduces the recorded P&L.
        for _, c in day0.iterrows():
            ts = pd.to_datetime(c["date"])
            if ts.time() < WAIT_MONITOR_START or ts.time() >= WAIT_MONITOR_END:
                continue
            hi, lo = float(c["high"]), float(c["low"])
            triggered = hi >= entry if sig == "BUY" else lo <= entry
            if not triggered:
                continue
            fill = hi if sig == "BUY" else lo          # live fills at candle high/low
            if _recalc_rr(sig, fill, sl, t1) < WAIT_RR_MIN:
                continue                                # live: keep monitoring later candles
            res.entered = True
            res.execution_price = fill
            execution_time = ts
            res.action = "WAIT->TRIGGERED"
            break
        if not res.entered:
            res.exit_reason = "SKIPPED"
            res.action_reason = f"No breakout by {WAIT_MONITOR_END.strftime('%H:%M')}"
            return res

    res.execution_time = execution_time
    exec_price = res.execution_price

    # ---- forward exit walk on 15-min candles, day by day ----
    d = pd.to_datetime(i15["date"])
    fwd_days = sorted({x for x in d.dt.date if x >= execution_date})[: max_hold_days + 1]

    running_high = running_low = None
    last_checked = execution_time

    for day in fwd_days:
        days_held = len(pd.bdate_range(execution_date, day)) - 1
        new_candles = i15.loc[(d.dt.date == day) & (d > last_checked)] \
                         .sort_values("date").reset_index(drop=True)
        if new_candles.empty:
            continue

        # C1 time-stop — day 0 only, first complete 75-min block after entry
        if days_held == 0:
            if _check_time_stop(sig, entry, execution_time, new_candles):
                blk = new_candles.iloc[4] if len(new_candles) >= 5 else new_candles.iloc[-1]
                res.exit_reason, res.exit_price = "TIME_STOP", float(blk["close"])
                res.exit_time = pd.to_datetime(blk["date"])
                return _finalize(res, exec_price, sig, execution_date)

        for _, c in new_candles.iterrows():
            ts = pd.to_datetime(c["date"])
            hi, lo, cl = float(c["high"]), float(c["low"]), float(c["close"])
            running_high = hi if running_high is None else max(running_high, hi)
            running_low = lo if running_low is None else min(running_low, lo)
            last_checked = ts

            # C3 trailing SL to breakeven at 50% of the way to T1
            if sig == "BUY":
                if running_high >= entry + 0.5 * (t1 - entry) and sl < entry:
                    sl, res.trailed_to_breakeven = max(sl, entry), True
            else:
                if running_low <= entry - 0.5 * (entry - t1) and sl > entry:
                    sl, res.trailed_to_breakeven = min(sl, entry), True
            res.sl = sl

            # SL first, then T1
            if sig == "BUY":
                if lo <= sl:
                    res.exit_reason, res.exit_price, res.exit_time = "SL_HIT", sl, ts
                    return _finalize(res, exec_price, sig, execution_date)
                if hi >= t1:
                    res.exit_reason, res.exit_price, res.exit_time = "T1_HIT", t1, ts
                    return _finalize(res, exec_price, sig, execution_date)
            else:
                if hi >= sl:
                    res.exit_reason, res.exit_price, res.exit_time = "SL_HIT", sl, ts
                    return _finalize(res, exec_price, sig, execution_date)
                if lo <= t1:
                    res.exit_reason, res.exit_price, res.exit_time = "T1_HIT", t1, ts
                    return _finalize(res, exec_price, sig, execution_date)

        # C2 reversal — end of a held day (days_held >= 1)
        if days_held >= 1 and _reversal_as_of(i75, day, sig):
            res.exit_reason = "REVERSAL"
            res.exit_price = float(new_candles.iloc[-1]["close"])
            res.exit_time = last_checked
            return _finalize(res, exec_price, sig, execution_date)

    # 5-day force exit at last seen 3PM / last close
    last_day = fwd_days[-1]
    last_day_candles = i15.loc[d.dt.date == last_day].sort_values("date")
    three_pm = last_day_candles[pd.to_datetime(last_day_candles["date"]).dt.time == CANDLE_3PM]
    res.exit_price = float(three_pm.iloc[-1]["close"]) if not three_pm.empty \
        else float(last_day_candles.iloc[-1]["close"])
    res.exit_time = pd.to_datetime(last_day_candles.iloc[-1]["date"])
    res.exit_reason = "EOD_CLOSE"
    return _finalize(res, exec_price, sig, execution_date)


def _finalize(res: SimResult, exec_price: float, sig: str, execution_date: _dt.date) -> SimResult:
    res.pnl_points = round(
        (res.exit_price - exec_price) if sig == "BUY" else (exec_price - res.exit_price), 2
    )
    if res.exit_time is not None:
        res.days_held = (res.exit_time.date() - execution_date).days
    return res
