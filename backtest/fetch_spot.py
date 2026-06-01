"""Bulk-fetch NSE cash (spot) daily for every traded symbol, for robust ADX. Resumable."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from backtest.features import load_spot_daily

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
    syms = sorted(set(
        str(s).strip().upper()
        for s in pd.read_csv(ROOT / "multiday_trade_results.csv", usecols=["symbol"])["symbol"].dropna()
    ))
    print(f"Spot universe: {len(syms)} symbols\n")
    ok, failed = 0, []
    for i, sym in enumerate(syms, 1):
        try:
            df = load_spot_daily(sym)
            ok += 1
            print(f"[{i:>2}/{len(syms)}] {sym:<12} OK ({len(df)} rows)")
        except Exception as exc:
            failed.append((sym, str(exc)[:90]))
            print(f"[{i:>2}/{len(syms)}] {sym:<12} FAIL: {str(exc)[:90]}")
    print(f"\nDone. {ok} ok, {len(failed)} failed.")
    for sym, err in failed:
        print(f"  FAILED {sym}: {err}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
