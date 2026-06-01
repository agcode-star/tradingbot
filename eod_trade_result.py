import logging
from datetime import time as dt_time
from pathlib import Path

import pandas as pd

from fetch_data import FetchDataError, fetch_historical_data
from kite_login import get_authenticated_client
from trade_logger import _read_trade_log
from utils.futures_mapper import get_active_future_symbol

LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
EOD_RESULT_PATH = BASE_DIR / "eod_trade_results.csv"
EOD_SUMMARY_PATH = BASE_DIR / "eod_daily_summary.csv"

EOD_SUMMARY_COLUMNS = [
    "date", "total_trades", "wins", "losses",
    "total_pnl_points", "total_profit",
    "total_pnl_points_315", "total_profit_315",
]

EOD_RESULT_COLUMNS = [
    "date", "symbol", "signal", "trend", "futures_symbol",
    "execution_price", "execution_time",
    "entry", "sl", "t1",
    "high", "low", "close_3pm", "close_315pm",
    "exit_price", "exit_reason",
    "pnl_points", "lot_size", "profit",
    "pnl_points_315", "profit_315",
]

CANDLE_3PM  = dt_time(15, 0)
CANDLE_315  = dt_time(15, 15)

_LOT_SIZE_CACHE: dict[str, int] | None = None


def _get_lot_size_map() -> dict[str, int]:
    global _LOT_SIZE_CACHE
    if _LOT_SIZE_CACHE is not None:
        return _LOT_SIZE_CACHE
    client = get_authenticated_client()
    instruments = client.instruments("NFO")
    lot_map = {}
    for inst in instruments:
        if inst.get("segment") == "NFO-FUT":
            name = str(inst.get("name", "")).strip().upper()
            if name and name not in lot_map:
                lot_map[name] = int(inst.get("lot_size", 1))
    _LOT_SIZE_CACHE = lot_map
    return lot_map


def _read_eod_results() -> pd.DataFrame:
    if not EOD_RESULT_PATH.exists():
        return pd.DataFrame(columns=EOD_RESULT_COLUMNS)
    df = pd.read_csv(EOD_RESULT_PATH)
    for col in EOD_RESULT_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    return df[EOD_RESULT_COLUMNS]


def _write_eod_results(df: pd.DataFrame) -> None:
    df.to_csv(EOD_RESULT_PATH, index=False)


def _append_daily_summary(date_str: str, results: list) -> None:
    total_trades = len(results)
    wins = sum(1 for r in results if r["pnl_points"] > 0)
    losses = total_trades - wins
    total_pnl_points = round(sum(r["pnl_points"] for r in results), 2)
    total_profit = round(sum(r["profit"] for r in results), 2)
    total_pnl_points_315 = round(sum(r["pnl_points_315"] for r in results), 2)
    total_profit_315 = round(sum(r["profit_315"] for r in results), 2)

    new_row = pd.DataFrame([{
        "date": date_str,
        "total_trades": total_trades,
        "wins": wins,
        "losses": losses,
        "total_pnl_points": total_pnl_points,
        "total_profit": total_profit,
        "total_pnl_points_315": total_pnl_points_315,
        "total_profit_315": total_profit_315,
    }])

    if EOD_SUMMARY_PATH.exists():
        existing = pd.read_csv(EOD_SUMMARY_PATH)
        existing = existing[existing["date"] != date_str]
        combined = pd.concat([existing, new_row], ignore_index=True)
    else:
        combined = new_row

    combined = combined.sort_values("date").reset_index(drop=True)
    combined.to_csv(EOD_SUMMARY_PATH, index=False)


def _process_trade(row: pd.Series, lot_size_map: dict) -> dict | None:
    symbol = str(row["symbol"]).strip().upper()
    signal = str(row["signal"]).strip().upper()
    trend = str(row.get("trend", "")).strip()
    client = get_authenticated_client()
    futures_symbol = get_active_future_symbol(symbol, client) or symbol
    execution_price = float(row["execution_price"])
    execution_time = pd.Timestamp(row["execution_time"])
    sl = float(row["sl"])
    t1 = float(row["t1"])
    trade_date = execution_time.date()

    try:
        data = fetch_historical_data(symbol, interval="15minute", days=2)
    except FetchDataError as exc:
        LOGGER.warning(f"{symbol}: Failed to fetch 15-min data → {exc}")
        return None

    if data.empty:
        LOGGER.warning(f"{symbol}: Empty 15-min data")
        return None

    data["date"] = pd.to_datetime(data["date"]).apply(
        lambda x: x.replace(tzinfo=None) if pd.notna(x) else pd.NaT
    )

    execution_candle_time = execution_time.floor("15min")

    candles = data[
        (data["date"].dt.date == trade_date)
        & (data["date"] >= execution_candle_time)
    ].copy().reset_index(drop=True)

    if candles.empty:
        LOGGER.warning(f"{symbol}: No candles after execution time {execution_time}")
        return None

    # 3:00 PM candle close
    candles_3pm = candles[candles["date"].dt.time == CANDLE_3PM]
    close_3pm = float(candles_3pm.iloc[-1]["close"]) if not candles_3pm.empty else None

    # 3:15 PM candle close (actual market close)
    candles_315 = candles[candles["date"].dt.time == CANDLE_315]
    close_315pm = float(candles_315.iloc[-1]["close"]) if not candles_315.empty else None

    # High and low across entire trade period
    trade_high = round(float(candles["high"].max()), 2)
    trade_low = round(float(candles["low"].min()), 2)

    # Walk candles in order — SL first, then T1
    exit_price = None
    exit_reason = None

    for _, candle in candles.iterrows():
        high = float(candle["high"])
        low = float(candle["low"])

        if signal == "BUY":
            if low <= sl:
                exit_price = sl
                exit_reason = "SL_HIT"
                break
            if high >= t1:
                exit_price = t1
                exit_reason = "T1_HIT"
                break
        elif signal == "SELL":
            if high >= sl:
                exit_price = sl
                exit_reason = "SL_HIT"
                break
            if low <= t1:
                exit_price = t1
                exit_reason = "T1_HIT"
                break

    # Fallback: 3:00 PM candle close
    if exit_price is None:
        exit_price = close_3pm if close_3pm is not None else round(float(candles.iloc[-1]["close"]), 2)
        exit_reason = "EOD_CLOSE"

    # P&L
    if signal == "BUY":
        pnl_points = round(exit_price - execution_price, 2)
    else:
        pnl_points = round(execution_price - exit_price, 2)

    lot_size = lot_size_map.get(symbol, 1)
    profit = round(pnl_points * lot_size, 2)

    # 3:15 PM P&L — use SL/T1 price if already exited, else 3:15 close
    if exit_reason in ("SL_HIT", "T1_HIT"):
        price_315 = exit_price
    else:
        price_315 = close_315pm or exit_price

    if signal == "BUY":
        pnl_points_315 = round(price_315 - execution_price, 2)
    else:
        pnl_points_315 = round(execution_price - price_315, 2)
    profit_315 = round(pnl_points_315 * lot_size, 2)

    return {
        "date": str(trade_date),
        "symbol": symbol,
        "signal": signal,
        "trend": trend,
        "futures_symbol": futures_symbol,
        "execution_price": execution_price,
        "execution_time": str(execution_time),
        "entry": float(row["entry"]),
        "sl": sl,
        "t1": t1,
        "high": trade_high,
        "low": trade_low,
        "close_3pm": close_3pm,
        "close_315pm": close_315pm,
        "exit_price": round(exit_price, 2),
        "exit_reason": exit_reason,
        "pnl_points": pnl_points,
        "lot_size": lot_size,
        "profit": profit,
        "pnl_points_315": pnl_points_315,
        "profit_315": profit_315,
    }


def run_eod_analysis(trade_date=None) -> None:
    """
    Process ENTERED and TRIGGERED trades for a given date.
    Appends results to eod_trade_results.csv.
    """
    target_date = (
        pd.Timestamp(trade_date).normalize()
        if trade_date
        else pd.Timestamp.now().normalize()
    )

    trade_log = _read_trade_log()

    if trade_log.empty:
        print("No trades in trade log.")
        return

    trade_log["execution_time"] = pd.to_datetime(
        trade_log["execution_time"], errors="coerce"
    )

    mask = (
        trade_log["execution_time"].dt.normalize() == target_date
    ) & (
        trade_log["result_status"]
        .astype("string")
        .str.upper()
        .str.strip()
        .isin(["ENTERED", "TRIGGERED"])
    )

    trades = trade_log[mask].copy()

    if trades.empty:
        print(f"No ENTERED/TRIGGERED trades for {target_date.date()}")
        return

    print(f"\nProcessing {len(trades)} trade(s) for {target_date.date()}...\n")
    print("=" * 75)

    lot_size_map = _get_lot_size_map()

    results = []
    for _, row in trades.iterrows():
        result = _process_trade(row, lot_size_map)
        if result is None:
            continue
        results.append(result)
        pnl_sign = "+" if result["pnl_points"] >= 0 else ""
        print(
            f"{result['symbol']:<12} | {result['signal']:<4} | "
            f"Exec: {result['execution_price']} | "
            f"Exit: {result['exit_price']} ({result['exit_reason']}) | "
            f"H: {result['high']} L: {result['low']} | "
            f"3PM: {result['close_3pm']} | "
            f"P&L: {pnl_sign}{result['pnl_points']} pts | "
            f"Lot: {result['lot_size']} | "
            f"Profit: {pnl_sign}₹{result['profit']}"
        )

    if not results:
        print("No results computed.")
        return

    # Append to CSV — replace same date+symbol if re-run
    existing = _read_eod_results()
    exec_date_str = str(target_date.date())

    if not existing.empty:
        new_symbols = [r["symbol"] for r in results]
        existing = existing[
            ~(
                (pd.to_datetime(existing["execution_time"]).dt.date.astype(str) == exec_date_str)
                & (existing["symbol"].isin(new_symbols))
            )
        ]

    new_df = pd.DataFrame(results)
    combined = pd.concat([existing, new_df], ignore_index=True)
    combined = combined.sort_values(["date", "symbol"]).reset_index(drop=True)
    _write_eod_results(combined)

    # Daily summary
    total_profit = round(sum(r["profit"] for r in results), 2)
    total_pnl_points = round(sum(r["pnl_points"] for r in results), 2)
    wins = sum(1 for r in results if r["pnl_points"] > 0)
    losses = sum(1 for r in results if r["pnl_points"] <= 0)
    sign = "+" if total_profit >= 0 else ""

    _append_daily_summary(exec_date_str, results)

    total_profit_315 = round(sum(r["profit_315"] for r in results), 2)
    total_pnl_points_315 = round(sum(r["pnl_points_315"] for r in results), 2)
    sign_315 = "+" if total_profit_315 >= 0 else ""

    print("\n" + "=" * 75)
    print(f"DATE           : {target_date.date()}")
    print(f"Trades         : {len(results)}  |  Wins: {wins}  |  Losses: {losses}")
    print(f"Total pts      : {sign}{total_pnl_points}  |  3:15 PM: {sign_315}{total_pnl_points_315}")
    print(f"Total P&L      : {sign}₹{total_profit}  |  3:15 PM: {sign_315}₹{total_profit_315}")
    print("=" * 75)
    print(f"Results saved to {EOD_RESULT_PATH.name}")
    print(f"Summary saved to {EOD_SUMMARY_PATH.name}")


if __name__ == "__main__":
    import sys

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    run_eod_analysis(date_arg)
