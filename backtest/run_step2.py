"""
Step 2 runner — eyeball a single symbol / single day point-in-time evaluation.

Usage (from project root, with venv):
    venv\\Scripts\\python.exe -m backtest.run_step2 [SYMBOL] [AS_OF_DATE]

Examples:
    venv\\Scripts\\python.exe -m backtest.run_step2
    venv\\Scripts\\python.exe -m backtest.run_step2 CIPLA 2026-05-28

Defaults: SYMBOL=CIPLA, AS_OF_DATE = the latest trading date present in the
intraday cache (so we slice everything before it and ask "what would the
evening-before scan have produced for that day?").
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys

import pandas as pd

from backtest.data_cache import load_or_fetch
from backtest.point_in_time import evaluate_as_of

DAILY_DAYS = 180
INTRADAY_DAYS = 60  # enough 75-min history to satisfy Senkou-B (52 bars) after slicing


def _fmt(ts) -> str:
    return "—" if ts is None or pd.isna(ts) else str(ts)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")

    symbol = (argv[0] if len(argv) >= 1 else "CIPLA").upper()
    as_of_arg = argv[1] if len(argv) >= 2 else None

    print(f"\n=== Step 2: point-in-time evaluation for {symbol} ===")

    daily = load_or_fetch(symbol, "day", DAILY_DAYS)
    intraday = load_or_fetch(symbol, "75minute", INTRADAY_DAYS)

    print(f"cached daily candles    : {len(daily)}  "
          f"({_fmt(pd.to_datetime(daily['date']).min())} -> {_fmt(pd.to_datetime(daily['date']).max())})")
    print(f"cached 75-min candles   : {len(intraday)}  "
          f"({_fmt(pd.to_datetime(intraday['date']).min())} -> {_fmt(pd.to_datetime(intraday['date']).max())})")

    if as_of_arg:
        as_of_date = _dt.date.fromisoformat(as_of_arg)
    else:
        # latest intraday calendar date in the cache
        as_of_date = pd.to_datetime(intraday["date"]).dt.date.max()

    print(f"\nas-of (execution) date  : {as_of_date}   "
          f"[signal may only use candles dated < {as_of_date}]")

    result = evaluate_as_of(daily, intraday, as_of_date)

    print("\n--- point-in-time slice (look-ahead guard) ---")
    print(f"daily candles used      : {result.daily_candles}  (last: {_fmt(result.last_daily_ts)})")
    print(f"75-min candles used     : {result.intraday_candles}  (last: {_fmt(result.last_intraday_ts)})")
    print(f"first EXCLUDED 75-min   : {_fmt(result.first_excluded_ts)}  <- not seen by the signal")

    print("\n--- signal (live generate_trade_signal) ---")
    print(f"signal                  : {result.signal}")
    print(f"setup_grade             : {result.setup_grade}")
    print(f"reason                  : {result.reason}")

    print("\n--- trade levels (live calculate_trade_levels) ---")
    if result.levels:
        for k, v in result.levels.items():
            print(f"  {k:8}: {v}")
    elif result.levels_error:
        print(f"  (levels error) {result.levels_error}")
    else:
        print("  (no BUY/SELL — WAIT/AVOID, no levels computed)")

    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
