"""
Task #12 — forward out-of-sample validation of the Rebuild-v1 paper gate.

Joins the paper-gate decision log (logs/paper_rebuild_log.csv — written live each
morning by paper_gate.evaluate) to the REALIZED outcomes (multiday_trade_results.csv),
then asks the only question that matters: among trades that actually executed, did the
ones the gate said ENTER beat the ones it said SKIP — out-of-sample (June+)?

This is the real test the in-sample +Rs117k could not give. The paper log only contains
forward decisions (May test rows were purged), so everything here is genuine OOS.

Run anytime; it reports the accumulating state until enough trades exist for a read.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PAPER_LOG = ROOT / "logs" / "paper_rebuild_log.csv"
MULTIDAY_CSV = ROOT / "multiday_trade_results.csv"

MIN_FOR_READ = 20   # below this, samples are too small to conclude


def _wr(df: pd.DataFrame) -> float:
    return (df["profit"] > 0).mean() * 100 if len(df) else 0.0


def run() -> None:
    if not PAPER_LOG.exists():
        print("\nNo paper-gate decisions logged yet (logs/paper_rebuild_log.csv missing).")
        print("It populates each morning morning_execution.py runs. Check back after June trades.\n")
        return

    paper = pd.read_csv(PAPER_LOG)
    paper["execution_date"] = pd.to_datetime(paper["execution_date"]).dt.date
    paper["symbol"] = paper["symbol"].astype(str).str.upper().str.strip()
    paper["signal"] = paper["signal"].astype(str).str.upper().str.strip()
    # one decision per (symbol, date, signal) — keep the latest if duplicated
    paper = paper.drop_duplicates(["symbol", "execution_date", "signal"], keep="last")

    md = pd.read_csv(MULTIDAY_CSV)
    md = md[md["exit_reason"].notna() & (md["exit_reason"].astype(str).str.strip() != "")].copy()
    md["execution_date"] = pd.to_datetime(md["execution_date"]).dt.date
    md["symbol"] = md["symbol"].astype(str).str.upper().str.strip()
    md["signal"] = md["signal"].astype(str).str.upper().str.strip()
    md["profit"] = pd.to_numeric(md["profit"], errors="coerce")

    joined = paper.merge(md[["symbol", "execution_date", "signal", "profit", "exit_reason"]],
                         on=["symbol", "execution_date", "signal"], how="inner")
    joined = joined[joined["profit"].notna()]

    print(f"\n=== Forward OOS validation — Rebuild-v1 paper gate ===")
    print(f"paper decisions logged : {len(paper)}")
    print(f"matched to outcomes    : {len(joined)}")
    if len(joined):
        lo, hi = joined["execution_date"].min(), joined["execution_date"].max()
        print(f"OOS window             : {lo} .. {hi}")

    if len(joined) == 0:
        print("\nNothing to score yet — no logged decision has a realized outcome.")
        print("Accumulates as June trades execute and exit. Re-run later.\n")
        return

    enter = joined[joined["gate_action"] == "ENTER"]
    skip = joined[joined["gate_action"] == "SKIP"]
    print("\n--- gate decision vs realized outcome (all live-executed trades) ---")
    for label, df in (("gate ENTER", enter), ("gate SKIP ", skip)):
        if len(df):
            exp = df["profit"].mean()
            print(f"  {label}: n={len(df):>3} | WR {_wr(df):>5.1f}% | "
                  f"P&L Rs{df['profit'].sum():>11,.0f} | exp Rs{exp:>8,.0f}/trade")
        else:
            print(f"  {label}: n=  0")

    # the OOS edge test
    print("\n--- verdict ---")
    if len(joined) < MIN_FOR_READ:
        print(f"ACCUMULATING: {len(joined)}/{MIN_FOR_READ} outcomes — too few to conclude. Keep logging.")
    elif len(enter) and len(skip):
        d_wr = _wr(enter) - _wr(skip)
        d_exp = enter["profit"].mean() - skip["profit"].mean()
        holds = d_wr > 0 and enter["profit"].mean() > skip["profit"].mean()
        print(f"ENTER vs SKIP: WR {d_wr:+.1f}pp | expectancy Rs{d_exp:+,.0f}/trade")
        print("EDGE HOLDS OOS (ENTER beats SKIP)." if holds
              else "EDGE DOES NOT HOLD OOS — rebuild v1 was likely in-sample overfit.")
        if enter["profit"].mean() <= 0:
            print("NOTE: even gate-ENTER expectancy is <=0 — selection improves but isn't yet profitable.")
    else:
        print("Need both ENTER and SKIP trades with outcomes to compare. Keep logging.")
    print()


if __name__ == "__main__":
    run()
