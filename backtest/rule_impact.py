"""
Strategy refinement — rule-impact tester on REAL trades (not a simulation).

The cleanest possible test for a SKIP/gate rule: take the 117 actually-executed
trades with their REAL recorded P&L, attach the signal-time conditions that led to
each, and ask "if this gate had been live, which trades vanish and what happens to
realized P&L?". Because we only ever REMOVE trades and keep their real outcomes,
there is no simulation and no futures-basis error — the numbers are exact.

Join: each executed trade (multiday_trade_results: symbol, signal, execution_date)
is matched to its scan in signal_history — same symbol & signal, Grade A, the latest
scan date strictly BEFORE execution_date (the evening-before scan). The scan's `reason`
string carries the condition flags (a flag is printed only when true), e.g.
'Daily RSI < 50', 'Volume Breakout', 'Chikou Bullish'.

Counter-trend RSI (the analysis's worst bucket): BUY with 'Daily RSI < 50' (buying
weakness) or SELL with 'Daily RSI > 50' (shorting strength).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd

from backtest.features import adx_asof

ROOT = Path(__file__).resolve().parent.parent
MULTIDAY_CSV = ROOT / "multiday_trade_results.csv"
SIGNAL_CSV = ROOT / "signal_history.csv"
MARKET_CSV = ROOT / "market_context.csv"


# -----------------------------------------------------------------------
# JOIN: executed trade -> its scan reason
# -----------------------------------------------------------------------

def load_trades_with_reason() -> pd.DataFrame:
    md = pd.read_csv(MULTIDAY_CSV)
    md = md[md["exit_reason"].notna() & (md["exit_reason"].astype(str).str.strip() != "")].copy()
    md["symbol"] = md["symbol"].astype(str).str.upper().str.strip()
    md["signal"] = md["signal"].astype(str).str.upper().str.strip()
    md["execution_date"] = pd.to_datetime(md["execution_date"])
    md["profit"] = pd.to_numeric(md["profit"], errors="coerce")

    sh = pd.read_csv(SIGNAL_CSV)
    sh["symbol"] = sh["symbol"].astype(str).str.upper().str.strip()
    sh["signal"] = sh["signal"].astype(str).str.upper().str.strip()
    sh["setup_grade"] = sh["setup_grade"].astype(str).str.upper().str.strip()
    sh["date"] = pd.to_datetime(sh["date"])
    sh = sh[sh["setup_grade"] == "A"]

    reasons, scan_dates = [], []
    for _, t in md.iterrows():
        cand = sh[(sh["symbol"] == t["symbol"]) & (sh["signal"] == t["signal"])
                  & (sh["date"] < t["execution_date"])]
        if cand.empty:
            reasons.append(None); scan_dates.append(pd.NaT)
        else:
            row = cand.loc[cand["date"].idxmax()]
            reasons.append(str(row["reason"])); scan_dates.append(row["date"])
    md["reason"] = reasons
    md["scan_date"] = scan_dates
    return _merge_regime(md.reset_index(drop=True))


# -----------------------------------------------------------------------
# REGIME — day-level context joined by execution_date
# -----------------------------------------------------------------------

def _merge_regime(md: pd.DataFrame) -> pd.DataFrame:
    mc = pd.read_csv(MARKET_CSV)
    mc["date"] = pd.to_datetime(mc["date"], format="mixed", dayfirst=True)  # mixed DD-MM-YYYY / ISO
    for c in ("nifty_prev_close", "nifty_pct_change", "nifty_close_315pm", "vix_first_candle"):
        mc[c] = pd.to_numeric(mc[c], errors="coerce")
    reg = pd.DataFrame({
        "execution_date": mc["date"],
        # MORNING-available (known ~9:15): opening gap + VIX at open
        "nifty_open_move": mc["nifty_pct_change"].abs(),
        "vix_open": mc["vix_first_candle"],
        # LOOK-AHEAD (diagnostic only): realized full-day move
        "nifty_day_move": ((mc["nifty_close_315pm"] - mc["nifty_prev_close"])
                           / mc["nifty_prev_close"] * 100).abs(),
    })
    md = md.merge(reg, on="execution_date", how="left")
    # NEW point-in-time feature: daily ADX(14) trend strength at scan time
    md["adx"] = [adx_asof(s, d) for s, d in zip(md["symbol"], md["execution_date"])]
    return md


def bucket_report(df: pd.DataFrame, col: str, bins: list, label: str) -> None:
    sub = df[df[col].notna()].copy()
    sub["bucket"] = pd.cut(sub[col], bins=bins, include_lowest=True)
    print(f"\n{label}  (n={len(sub)})")
    for b, g in sub.groupby("bucket", observed=True):
        s = Stats.of(g)
        print(f"  {str(b):<16} n={s.n:>3} | WR {s.wr:>5.1f}% | P&L Rs{s.profit:>12,.0f}")


# -----------------------------------------------------------------------
# GATES — each returns True if the trade should be SKIPPED
# -----------------------------------------------------------------------

def gate_counter_trend_rsi(row) -> bool:
    r = row["reason"] or ""
    if row["signal"] == "BUY" and "Daily RSI < 50" in r:
        return True
    if row["signal"] == "SELL" and "Daily RSI > 50" in r:
        return True
    return False


def gate_require_volume_breakout(row) -> bool:
    return "Volume Breakout" not in (row["reason"] or "")


def gate_high_vix(row) -> bool:
    v = row.get("vix_open")
    return bool(pd.notna(v) and v > 18.0)


def gate_counter_trend_or_high_vix(row) -> bool:
    return gate_counter_trend_rsi(row) or gate_high_vix(row)


def gate_weak_trend(row, adx_min: float = 20.0) -> bool:
    v = row.get("adx")
    return bool(pd.isna(v) or v < adx_min)


def gate_rebuild_v1(row) -> bool:
    """Coherent momentum selection: aligned RSI + trend present (ADX>=20) + not high-vol."""
    return gate_counter_trend_rsi(row) or gate_weak_trend(row) or gate_high_vix(row)


GATES: dict[str, Callable] = {
    "kill counter-trend RSI": gate_counter_trend_rsi,
    "require Volume Breakout": gate_require_volume_breakout,
    "skip VIX-open > 18": gate_high_vix,
    "counter-trend RSI + VIX>18": gate_counter_trend_or_high_vix,
    "skip weak trend (ADX<20)": gate_weak_trend,
    "REBUILD v1 (RSI+ADX+VIX)": gate_rebuild_v1,
}


# -----------------------------------------------------------------------
# REPORT
# -----------------------------------------------------------------------

@dataclass
class Stats:
    n: int
    wins: int
    profit: float

    @property
    def wr(self) -> float:
        return (self.wins / self.n * 100) if self.n else 0.0

    @classmethod
    def of(cls, df: pd.DataFrame) -> "Stats":
        return cls(len(df), int((df["profit"] > 0).sum()), float(df["profit"].sum()))

    def line(self, label: str) -> str:
        return f"{label:<26} n={self.n:>3} | WR {self.wr:>5.1f}% | P&L Rs{self.profit:>12,.0f}"


def run() -> None:
    md = load_trades_with_reason()
    matched = md[md["reason"].notna()].copy()
    unmatched = len(md) - len(matched)

    print(f"\n=== Rule-impact tester — {len(md)} executed trades "
          f"({len(matched)} matched to a scan, {unmatched} unmatched) ===\n")
    base = Stats.of(matched)
    print(base.line("BASELINE (all matched)"))
    print("-" * 64)

    for name, gate in GATES.items():
        skip_mask = matched.apply(gate, axis=1)
        removed = matched[skip_mask]
        kept = matched[~skip_mask]
        print(f"\nRULE: {name}")
        print("  " + Stats.of(removed).line("removed"))
        print("  " + Stats.of(kept).line("KEPT"))
        delta = base.profit - Stats.of(kept).profit  # positive == removed trades were net losers
        print(f"  -> realized P&L change from applying gate: "
              f"Rs{Stats.of(kept).profit - base.profit:+,.0f} "
              f"(kept WR {Stats.of(kept).wr:.1f}% vs baseline {base.wr:.1f}%)")

    # --- overfitting probe: sweep the rebuild-v1 ADX threshold ---
    # A real edge degrades gracefully across nearby thresholds; an overfit one swings wildly.
    print("\n" + "=" * 64)
    print("REBUILD v1 ADX-THRESHOLD SENSITIVITY  (RSI aligned + VIX<=18 + ADX>=t)")
    for t in (12, 15, 18, 20, 22, 25):
        kept = matched[~matched.apply(
            lambda r: gate_counter_trend_rsi(r) or gate_high_vix(r)
            or pd.isna(r.get("adx")) or r["adx"] < t, axis=1)]
        s = Stats.of(kept)
        print(f"  ADX>={t:>2}: n={s.n:>3} | WR {s.wr:>5.1f}% | P&L Rs{s.profit:>11,.0f}")

    # --- robustness: temporal split (proxy for out-of-sample; true fwd OOS needs June) ---
    mid = matched["execution_date"].sort_values().iloc[len(matched) // 2]
    print(f"\nTEMPORAL SPLIT at {mid.date()}  (rebuild v1 = RSI+ADX>=20+VIX<=18)")
    for name, part in (("early half", matched[matched["execution_date"] < mid]),
                       ("late half ", matched[matched["execution_date"] >= mid])):
        kept = part[~part.apply(gate_rebuild_v1, axis=1)]
        s = Stats.of(kept)
        print(f"  {name}: kept n={s.n:>2} | WR {s.wr:>5.1f}% | P&L Rs{s.profit:>11,.0f}")

    # --- regime breakdown (judge by WR discrimination, not P&L) ---
    print("\n" + "=" * 64)
    print("REGIME BREAKDOWN  (WR is the edge test; P&L alone just tracks trade count)")
    bucket_report(matched, "nifty_day_move", [0, 0.3, 0.7, 99],
                  "[DIAGNOSTIC / look-ahead] |Nifty full-day move %|")
    bucket_report(matched, "nifty_open_move", [0, 0.2, 0.5, 99],
                  "[TRADEABLE / morning] |Nifty opening gap %|")
    bucket_report(matched, "vix_open", [0, 14, 16, 18, 99],
                  "[TRADEABLE / morning] VIX at open")
    bucket_report(matched, "adx", [0, 15, 20, 25, 100],
                  "[TRADEABLE / point-in-time] daily ADX(14) trend strength")
    print()


if __name__ == "__main__":
    run()
