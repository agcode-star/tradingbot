"""
One-time backfill script.
Fills close_315pm, pnl_points_315, profit_315 for existing rows in
eod_trade_results.csv, then rebuilds eod_daily_summary.csv.
"""
import logging
from datetime import time as dt_time
from pathlib import Path

import pandas as pd

from eod_trade_result import (
    EOD_RESULT_COLUMNS,
    EOD_RESULT_PATH,
    EOD_SUMMARY_COLUMNS,
    EOD_SUMMARY_PATH,
    CANDLE_315,
)
from fetch_data import FetchDataError, fetch_historical_data

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
LOGGER = logging.getLogger(__name__)


def _fetch_315_close(symbol: str, trade_date: str) -> float | None:
    target = pd.Timestamp(trade_date).date()
    days_back = (pd.Timestamp.now().date() - target).days + 2
    days_back = max(days_back, 2)

    try:
        data = fetch_historical_data(symbol, interval="15minute", days=days_back)
    except FetchDataError as exc:
        LOGGER.warning(f"{symbol} {trade_date}: fetch failed → {exc}")
        return None

    if data.empty:
        return None

    data["date"] = pd.to_datetime(data["date"]).apply(
        lambda x: x.replace(tzinfo=None) if pd.notna(x) else pd.NaT
    )

    candle = data[
        (data["date"].dt.date == target)
        & (data["date"].dt.time == CANDLE_315)
    ]

    return float(candle.iloc[-1]["close"]) if not candle.empty else None


def _rebuild_summary(df: pd.DataFrame) -> None:
    rows = []
    for date_str, group in df.groupby("date"):
        total_trades = len(group)
        wins  = int((group["pnl_points"] > 0).sum())
        losses = total_trades - wins
        rows.append({
            "date":                 date_str,
            "total_trades":         total_trades,
            "wins":                 wins,
            "losses":               losses,
            "total_pnl_points":     round(group["pnl_points"].sum(), 2),
            "total_profit":         round(group["profit"].sum(), 2),
            "total_pnl_points_315": round(group["pnl_points_315"].sum(), 2),
            "total_profit_315":     round(group["profit_315"].sum(), 2),
        })

    summary = pd.DataFrame(rows, columns=EOD_SUMMARY_COLUMNS)
    summary = summary.sort_values("date").reset_index(drop=True)
    summary.to_csv(EOD_SUMMARY_PATH, index=False)
    LOGGER.info(f"Summary rebuilt → {EOD_SUMMARY_PATH.name}")


def run_backfill() -> None:
    if not EOD_RESULT_PATH.exists():
        print("eod_trade_results.csv not found — nothing to backfill.")
        return

    df = pd.read_csv(EOD_RESULT_PATH)

    for col in EOD_RESULT_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA

    needs_backfill = df["close_315pm"].isna() | (df["close_315pm"] == "")
    total = int(needs_backfill.sum())

    if total == 0:
        print("All rows already have 315 data — nothing to backfill.")
        _rebuild_summary(df)
        return

    print(f"\nBackfilling {total} row(s)...\n")
    print("=" * 70)

    for idx in df[needs_backfill].index:
        row         = df.loc[idx]
        symbol      = str(row["symbol"]).strip().upper()
        signal      = str(row["signal"]).strip().upper()
        exit_reason = str(row["exit_reason"]).strip()
        exit_price  = float(row["exit_price"])
        exec_price  = float(row["execution_price"])
        lot_size    = float(row["lot_size"]) if pd.notna(row.get("lot_size")) else 1
        trade_date  = str(row["date"])

        if exit_reason in ("SL_HIT", "T1_HIT"):
            close_315pm    = exit_price
            pnl_points_315 = float(row["pnl_points"])
            profit_315     = float(row["profit"])
            source         = exit_reason
        else:
            close_315pm = _fetch_315_close(symbol, trade_date)

            if close_315pm is None:
                LOGGER.warning(f"{symbol} {trade_date}: 3:15 candle not found — using exit_price as fallback")
                close_315pm = exit_price

            if signal == "BUY":
                pnl_points_315 = round(close_315pm - exec_price, 2)
            else:
                pnl_points_315 = round(exec_price - close_315pm, 2)

            profit_315 = round(pnl_points_315 * lot_size, 2)
            source     = "EOD_CLOSE"

        df.at[idx, "close_315pm"]    = close_315pm
        df.at[idx, "pnl_points_315"] = pnl_points_315
        df.at[idx, "profit_315"]     = profit_315

        sign = "+" if pnl_points_315 >= 0 else ""
        print(
            f"{symbol:<12} | {trade_date} | {source:<12} | "
            f"3:15 close: {close_315pm} | "
            f"P&L: {sign}{pnl_points_315} pts | Profit: {sign}₹{profit_315}"
        )

    df = df[EOD_RESULT_COLUMNS]
    df.to_csv(EOD_RESULT_PATH, index=False)
    print("\n" + "=" * 70)
    print(f"Results updated → {EOD_RESULT_PATH.name}")

    _rebuild_summary(df)
    print(f"Summary updated → {EOD_SUMMARY_PATH.name}")


if __name__ == "__main__":
    run_backfill()
