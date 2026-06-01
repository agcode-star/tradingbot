"""
Step 5 — calibration harness: replay recorded trades through the backtester and
measure fidelity.

For each row in multiday_trade_results.csv we re-run the point-in-time pipeline for
(symbol, execution_date) and compare the simulated result against what the live bot
actually recorded:

    signal / grade   (evaluate_as_of)
    entry / sl / t1  (calculate_trade_levels)
    execution_price  (morning ENTER/WAIT fill)
    exit_reason      (Group C exit walk)
    pnl_points       (points)
    gross profit     (points * lot — the live-recorded number; costs.pnl_breakdown)

Two modes:
  * mode="full"     — use the backtester's OWN computed levels (end-to-end signal +
                      level + exit fidelity).
  * mode="recorded" — feed the RECORDED entry/sl/t1/execution_price and only exercise
                      the exit walk (isolates exit-logic fidelity from level repro).

DATA CAVEAT (read before trusting any "match"): the cache holds the CURRENTLY active
futures contract. Recorded May-expiry trades were on the May contract; cached prices
are a later contract and differ by basis (widest early-cycle, ->0 at expiry). A few
points of basis can flip whether an SL/T1 level is touched. Exact gross reproduction
therefore needs point-in-time contract data; until then treat deltas as basis-limited,
not as logic errors. Trades whose symbol has no cache are reported NO_DATA, not failed.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pandas as pd

from backtest.costs import pnl_breakdown
from backtest.data_cache import _cache_path, load_or_fetch
from backtest.point_in_time import evaluate_as_of
from backtest.trade_sim import simulate_trade_full

LOGGER = logging.getLogger(__name__)

MULTIDAY_CSV = Path(__file__).resolve().parent.parent / "multiday_trade_results.csv"
DAILY_DAYS, I75_DAYS, I15_DAYS = 180, 60, 60

# match tolerances
PRICE_TOL_PCT = 0.001      # 0.1% — level/fill considered "matching"
PNL_TOL_PTS = 1.0          # points
BASIS_TOL = 0.003          # 0.3% exec-price delta — boundary between clean and basis-distorted


@dataclass
class TradeCal:
    symbol: str
    date: _dt.date
    rec_signal: str
    rec_exit: str
    rec_pnl_pts: float
    rec_profit: float
    rec_lot: int
    status: str = ""              # OK / NO_DATA / NO_SIGNAL / ERROR
    sim_signal: str = ""
    signal_match: Optional[bool] = None
    entry_dpct: Optional[float] = None
    sl_dpct: Optional[float] = None
    t1_dpct: Optional[float] = None
    exec_dpct: Optional[float] = None
    sim_exit: str = ""
    exit_match: Optional[bool] = None
    sim_pnl_pts: Optional[float] = None
    pnl_pts_delta: Optional[float] = None
    sim_gross: Optional[float] = None
    sim_net: Optional[float] = None
    gross_delta: Optional[float] = None
    note: str = ""


def _has_cache(symbol: str) -> bool:
    return (_cache_path(symbol, "day", DAILY_DAYS).exists()
            and _cache_path(symbol, "75minute", I75_DAYS).exists()
            and _cache_path(symbol, "15minute", I15_DAYS).exists())


def _dpct(sim: Optional[float], rec: float) -> Optional[float]:
    if sim is None or rec in (None, 0) or pd.isna(rec):
        return None
    return (sim - rec) / abs(rec)


def calibrate_trade(row: pd.Series, mode: str) -> TradeCal:
    symbol = str(row["symbol"]).strip().upper()
    date = pd.to_datetime(row["execution_date"]).date()
    rec_lot = int(row["lot_size"]) if not pd.isna(row.get("lot_size")) else 1
    tc = TradeCal(
        symbol=symbol, date=date,
        rec_signal=str(row["signal"]).strip().upper(),
        rec_exit=str(row.get("exit_reason", "")).strip(),
        rec_pnl_pts=float(row.get("pnl_points")) if not pd.isna(row.get("pnl_points")) else float("nan"),
        rec_profit=float(row.get("profit")) if not pd.isna(row.get("profit")) else float("nan"),
        rec_lot=rec_lot,
    )

    if not _has_cache(symbol):
        tc.status = "NO_DATA"
        return tc

    try:
        daily = load_or_fetch(symbol, "day", DAILY_DAYS)
        i75 = load_or_fetch(symbol, "75minute", I75_DAYS)
        i15 = load_or_fetch(symbol, "15minute", I15_DAYS)

        sig = evaluate_as_of(daily, i75, date)
        tc.sim_signal = sig.signal
        tc.signal_match = (sig.signal == tc.rec_signal)

        if mode == "recorded":
            entry, sl, t1 = float(row["entry"]), float(row["sl"]), float(row["t1"])
            levels = {"entry": entry, "sl": sl, "t1": t1, "risk": abs(entry - sl)}
            sim_signal = tc.rec_signal
        else:
            if sig.signal not in ("BUY", "SELL") or not sig.levels:
                tc.status = "NO_SIGNAL"
                tc.note = f"sim={sig.signal}"
                return tc
            levels = sig.levels
            sim_signal = sig.signal
            tc.entry_dpct = _dpct(levels["entry"], float(row["entry"]))
            tc.sl_dpct = _dpct(levels["sl"], float(row["sl"]))
            tc.t1_dpct = _dpct(levels["t1"], float(row["t1"]))

        r = simulate_trade_full(daily, i75, i15, date, sim_signal, levels)
        tc.status = "OK"
        tc.exec_dpct = _dpct(r.execution_price, float(row["execution_price"]))
        tc.sim_exit = r.exit_reason
        tc.exit_match = (r.exit_reason == tc.rec_exit)
        tc.sim_pnl_pts = r.pnl_points
        if r.pnl_points is not None and not pd.isna(tc.rec_pnl_pts):
            tc.pnl_pts_delta = round(r.pnl_points - tc.rec_pnl_pts, 2)
        if r.pnl_points is not None and r.execution_price is not None and r.exit_price is not None:
            bk = pnl_breakdown(r.pnl_points, r.execution_price, r.exit_price, rec_lot, sim_signal)
            tc.sim_gross = bk["gross_profit"]
            tc.sim_net = bk["net_profit"]
            if not pd.isna(tc.rec_profit):
                tc.gross_delta = round(bk["gross_profit"] - tc.rec_profit, 2)
    except Exception as exc:
        tc.status = "ERROR"
        tc.note = str(exc)[:80]
    return tc


def run(mode: str, symbol_filter: Optional[str], limit: Optional[int]) -> None:
    df = pd.read_csv(MULTIDAY_CSV)
    df = df[df["exit_reason"].notna() & (df["exit_reason"].astype(str).str.strip() != "")]
    if symbol_filter:
        df = df[df["symbol"].astype(str).str.upper() == symbol_filter.upper()]
    if limit:
        df = df.head(limit)

    results = [calibrate_trade(row, mode) for _, row in df.iterrows()]

    print(f"\n=== Step 5 calibration (mode={mode}) — {len(results)} recorded trades ===\n")
    hdr = (f"{'symbol':<11}{'date':<12}{'sig':<10}{'exit(rec/sim)':<22}"
           f"{'pnlD_pts':>9}{'grossD_Rs':>12}  notes")
    print(hdr); print("-" * len(hdr))
    have = [tc for tc in results if tc.status == "OK"]
    for tc in results:
        sigcol = (tc.rec_signal if tc.signal_match else f"{tc.rec_signal}/{tc.sim_signal or '-'}")
        if tc.status != "OK":
            print(f"{tc.symbol:<11}{str(tc.date):<12}{sigcol:<10}{tc.status:<22}{'':>9}{'':>12}  {tc.note}")
            continue
        exitcol = tc.rec_exit if tc.exit_match else f"{tc.rec_exit}->{tc.sim_exit}"
        pd_ = f"{tc.pnl_pts_delta:+.2f}" if tc.pnl_pts_delta is not None else "-"
        gd = f"{tc.gross_delta:+,.0f}" if tc.gross_delta is not None else "-"
        print(f"{tc.symbol:<11}{str(tc.date):<12}{sigcol:<10}{exitcol:<22}{pd_:>9}{gd:>12}  {tc.note}")

    # aggregates
    n = len(results)
    nodata = sum(1 for tc in results if tc.status == "NO_DATA")
    nosig = sum(1 for tc in results if tc.status == "NO_SIGNAL")
    err = sum(1 for tc in results if tc.status == "ERROR")
    sig_ok = sum(1 for tc in have if tc.signal_match)
    exit_ok = sum(1 for tc in have if tc.exit_match)
    pnl_close = sum(1 for tc in have if tc.pnl_pts_delta is not None and abs(tc.pnl_pts_delta) <= PNL_TOL_PTS)
    rec_gross = sum(tc.rec_profit for tc in have if not pd.isna(tc.rec_profit))
    sim_gross = sum(tc.sim_gross for tc in have if tc.sim_gross is not None)

    print("\n--- fidelity summary ---")
    print(f"trades                  : {n}  (OK {len(have)} | NO_DATA {nodata} | NO_SIGNAL {nosig} | ERROR {err})")
    if not have:
        print(); return

    print(f"signal match            : {sig_ok}/{len(have)}")
    print(f"exit-reason match       : {exit_ok}/{len(have)}")
    print(f"pnl within {PNL_TOL_PTS} pt        : {pnl_close}/{len(have)}")
    print(f"sum gross (recorded)    : Rs{rec_gross:,.0f}  (basis-corrupted full set — NOT a verdict)")
    print(f"sum gross (simulated)   : Rs{sim_gross:,.0f}  (basis-corrupted full set — NOT a verdict)")

    # --- basis bucketing: |exec_dpct| is a direct per-trade basis proxy ---
    # If exits mismatch BECAUSE of basis, exit-match must rise sharply as basis -> 0.
    measured = [tc for tc in have if tc.exec_dpct is not None]
    lo = [tc for tc in measured if abs(tc.exec_dpct) <= BASIS_TOL]   # clean
    hi = [tc for tc in measured if abs(tc.exec_dpct) > BASIS_TOL]    # basis-distorted

    def _match_rate(bucket):
        return (sum(1 for tc in bucket if tc.exit_match), len(bucket))

    lo_ok, lo_n = _match_rate(lo)
    hi_ok, hi_n = _match_rate(hi)
    print("\n--- basis check (exec-price delta = basis proxy) ---")
    print(f"low basis  |dpct|<={BASIS_TOL*100:.1f}% : exit match {lo_ok}/{lo_n}"
          + (f" ({lo_ok/lo_n*100:.0f}%)" if lo_n else ""))
    print(f"high basis |dpct|> {BASIS_TOL*100:.1f}% : exit match {hi_ok}/{hi_n}"
          + (f" ({hi_ok/hi_n*100:.0f}%)" if hi_n else ""))

    # --- trustworthy subset: low-basis AND exit matched -> net-of-costs edge ---
    trust = [tc for tc in lo if tc.exit_match]
    t_rec = sum(tc.rec_profit for tc in trust if not pd.isna(tc.rec_profit))
    t_gross = sum(tc.sim_gross for tc in trust if tc.sim_gross is not None)
    t_net = sum(tc.sim_net for tc in trust if tc.sim_net is not None)
    wins = sum(1 for tc in trust if tc.sim_net is not None and tc.sim_net > 0)
    print("\n--- trustworthy subset (low-basis & exit-matched) ---")
    print(f"trades                  : {len(trust)}  (win rate {wins}/{len(trust)}"
          + (f" = {wins/len(trust)*100:.0f}%)" if trust else ")"))
    print(f"recorded gross          : Rs{t_rec:,.0f}")
    print(f"simulated gross         : Rs{t_gross:,.0f}  (should track recorded == fidelity)")
    print(f"simulated NET (-costs)  : Rs{t_net:,.0f}  <- honest cost-aware edge on this slice")
    print()


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["full", "recorded"], default="full")
    ap.add_argument("--symbol", default=None)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    run(args.mode, args.symbol, args.limit)
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
