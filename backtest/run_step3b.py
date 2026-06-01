"""
Step 3b runner — full morning-validation + Group C exit simulation for one signal.

Usage:
    venv\\Scripts\\python.exe -m backtest.run_step3b [SYMBOL] [AS_OF_DATE]

No AS_OF_DATE -> most recent execution day with a BUY/SELL signal and room to walk.
"""

from __future__ import annotations

import datetime as _dt
import logging
import sys

import pandas as pd

from backtest.bias_pit import bias_skip_hook, get_biases_as_of, parent_index
from backtest.costs import get_lot_size, pnl_breakdown
from backtest.data_cache import load_or_fetch
from backtest.point_in_time import evaluate_as_of
from backtest.trade_sim import simulate_trade_full

DAILY_DAYS, I75_DAYS, I15_DAYS = 180, 60, 60


def _find_recent_signal(daily, i75, i15):
    days = sorted(set(pd.to_datetime(i15["date"]).dt.date))
    last = days[-1]
    for d in reversed(days):
        if d >= last:
            continue
        res = evaluate_as_of(daily, i75, d)
        if res.signal in ("BUY", "SELL") and res.levels:
            return d, res
    return None, None


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s | %(message)s")
    symbol = (argv[0] if len(argv) >= 1 else "CIPLA").upper()
    as_of_arg = argv[1] if len(argv) >= 2 else None

    print(f"\n=== Step 3b: morning + Group C simulation for {symbol} ===")
    daily = load_or_fetch(symbol, "day", DAILY_DAYS)
    i75 = load_or_fetch(symbol, "75minute", I75_DAYS)
    i15 = load_or_fetch(symbol, "15minute", I15_DAYS)

    if as_of_arg:
        as_of = _dt.date.fromisoformat(as_of_arg)
        sig = evaluate_as_of(daily, i75, as_of)
    else:
        as_of, sig = _find_recent_signal(daily, i75, i15)

    if sig is None or sig.signal not in ("BUY", "SELL") or not sig.levels:
        print("No BUY/SELL signal with valid levels found in the cached window.")
        return 0

    lv = sig.levels
    print(f"execution date          : {as_of}")
    print(f"signal                  : {sig.signal} / {sig.setup_grade}")
    print(f"levels                  : entry {lv['entry']}  sl {lv['sl']}  t1 {lv['t1']}  (risk {lv['risk']})")

    # --- Step 3c: Group A market-bias gate (point-in-time) ---
    parent = parent_index(symbol)
    biases = get_biases_as_of(as_of, [parent])
    print(f"\n--- bias gate (Group A) ---")
    print(f"parent index            : {parent}")
    print(f"index bias @ {as_of}    : {biases[parent]}")
    hook = bias_skip_hook(symbol, sig.signal, sig.setup_grade, biases)

    r = simulate_trade_full(daily, i75, i15, as_of, sig.signal, lv, bias_skip=hook)

    print("\n--- morning validation ---")
    print(f"decision price (~9:30)  : {r.decision_price}")
    print(f"action                  : {r.action}  ({r.action_reason})")

    print("\n--- outcome ---")
    if not r.entered:
        print(f"NOT ENTERED             : {r.exit_reason} — {r.action_reason}")
        return 0
    print(f"entered @               : {r.execution_price}  ({r.execution_time})")
    print(f"trailed to breakeven    : {r.trailed_to_breakeven}  (final SL {r.sl})")
    print(f"exit                    : {r.exit_reason} @ {r.exit_price}  ({r.exit_time})")
    print(f"days held               : {r.days_held}")
    print(f"P&L (points)            : {r.pnl_points}")
    if r.pnl_points is not None and lv["risk"]:
        print(f"R multiple (gross)      : {r.pnl_points / lv['risk']:+.2f}R")

    # --- Step 4: lot, costs, net P&L ---
    if r.pnl_points is not None and r.execution_price is not None and r.exit_price is not None:
        lot = get_lot_size(symbol)
        bk = pnl_breakdown(r.pnl_points, r.execution_price, r.exit_price, lot, sig.signal)
        c = bk["costs"]
        print("\n--- P&L (Step 4: lot + costs) ---")
        print(f"lot size                : {lot}")
        print(f"gross profit (pts*lot)  : Rs{bk['gross_profit']:,.2f}   <- matches live")
        print(f"costs                   : Rs{c['total_costs']:,.2f}  "
              f"(brk {c['brokerage']} | stt {c['stt']} | exch {c['exch_txn']} | "
              f"gst {c['gst']} | stamp {c['stamp']} | slip {c['slippage']})")
        print(f"NET profit              : Rs{bk['net_profit']:,.2f}")
        if lv["risk"]:
            print(f"R multiple (net)        : {bk['net_profit'] / (lv['risk'] * lot):+.2f}R")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
