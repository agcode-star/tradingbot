"""
Step 3 runner — eyeball the SL/T1 exit walk for one fired signal.

Usage:
    venv\\Scripts\\python.exe -m backtest.run_step3 [SYMBOL] [AS_OF_DATE]

With no AS_OF_DATE it auto-picks the most RECENT execution day that produced a
BUY/SELL signal and still has forward candles to walk.
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys

import pandas as pd

from backtest.data_cache import load_or_fetch
from backtest.point_in_time import evaluate_as_of
from backtest.exit_walker import simulate_trade

DAILY_DAYS = 180
INTRADAY_DAYS = 60
MAX_HOLD_DAYS = 5


def _trading_dates(intraday: pd.DataFrame) -> list[_dt.date]:
    return sorted(set(pd.to_datetime(intraday["date"]).dt.date))


def _find_recent_signal(daily, intraday, trading_dates):
    """Most recent execution date with a BUY/SELL + valid levels + room to walk."""
    last_day = trading_dates[-1]
    for d in reversed(trading_dates):
        if d >= last_day:  # need at least one forward day to walk
            continue
        res = evaluate_as_of(daily, intraday, d)
        if res.signal in ("BUY", "SELL") and res.levels:
            return d, res
    return None, None


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    symbol = (argv[0] if len(argv) >= 1 else "CIPLA").upper()
    as_of_arg = argv[1] if len(argv) >= 2 else None

    print(f"\n=== Step 3: SL/T1 exit walk for {symbol} ===")
    daily = load_or_fetch(symbol, "day", DAILY_DAYS)
    intraday = load_or_fetch(symbol, "75minute", INTRADAY_DAYS)
    tdates = _trading_dates(intraday)

    if as_of_arg:
        as_of = _dt.date.fromisoformat(as_of_arg)
        res = evaluate_as_of(daily, intraday, as_of)
    else:
        as_of, res = _find_recent_signal(daily, intraday, tdates)

    if res is None or res.signal not in ("BUY", "SELL") or not res.levels:
        print("No BUY/SELL signal with valid levels found in the cached window.")
        return 0

    print(f"execution date          : {as_of}")
    print(f"signal                  : {res.signal} / {res.setup_grade}")
    print(f"reason                  : {res.reason}")
    lv = res.levels
    print(f"levels                  : entry {lv['entry']}  sl {lv['sl']}  "
          f"t1 {lv['t1']}  (risk {lv['risk']})")

    outcome = simulate_trade(intraday, as_of, res.signal, lv, max_hold_days=MAX_HOLD_DAYS)

    print("\n--- candle tape (entry day onward) ---")
    for ts, tag, hi, lo in outcome.tape[:24]:
        print(f"  {ts}  {tag:11} H={hi:<10} L={lo}")

    print("\n--- outcome ---")
    print(f"entered                 : {outcome.entered}  (fill @ {outcome.entry_fill_ts})")
    print(f"exit                    : {outcome.exit_reason} @ {outcome.exit_price}  "
          f"({outcome.exit_ts})")
    print(f"candles walked          : {outcome.candles_walked}   days held: {outcome.days_held}")
    print(f"P&L (points)            : {outcome.pnl_points}")
    if outcome.entered and outcome.pnl_points is not None:
        rr = (outcome.pnl_points / lv['risk']) if lv['risk'] else 0
        print(f"R multiple              : {rr:+.2f}R")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
