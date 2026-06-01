"""
Step 5 helper — bulk-fetch the cache for every symbol in the recorded trade log.

Reads the unique symbols from multiday_trade_results.csv and pulls day(180) +
75minute(60) + 15minute(60) for each via load_or_fetch. Resumable: load_or_fetch
skips any window already on disk, so re-running only fills gaps.

Basis-limited (per user decision): fetch_historical_data resolves the CURRENTLY
active futures contract. Recorded May trades were on the May contract, so early-cycle
prices differ by a few points of basis — accepted for the logic-level calibration.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from backtest.data_cache import load_or_fetch

LOGGER = logging.getLogger(__name__)
MULTIDAY_CSV = Path(__file__).resolve().parent.parent / "multiday_trade_results.csv"
INTERVALS = [("day", 180), ("75minute", 60), ("15minute", 60)]


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
    syms = sorted(set(
        str(s).strip().upper()
        for s in pd.read_csv(MULTIDAY_CSV, usecols=["symbol"])["symbol"].dropna()
    ))
    print(f"Universe: {len(syms)} symbols\n")

    ok, failed = [], []
    for i, sym in enumerate(syms, 1):
        try:
            for interval, days in INTERVALS:
                load_or_fetch(sym, interval, days)
            ok.append(sym)
            print(f"[{i:>2}/{len(syms)}] {sym:<12} OK")
        except Exception as exc:
            failed.append((sym, str(exc)[:100]))
            print(f"[{i:>2}/{len(syms)}] {sym:<12} FAIL: {str(exc)[:100]}")

    print(f"\nDone. {len(ok)} ok, {len(failed)} failed.")
    for sym, err in failed:
        print(f"  FAILED {sym}: {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
