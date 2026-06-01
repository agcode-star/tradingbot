import logging
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path

import pandas as pd

from fetch_data import FetchDataError, fetch_historical_data
from indicators import apply_all_indicators
from kite_login import get_authenticated_client
from trade_logger import _read_trade_log

LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
MULTIDAY_PATH = BASE_DIR / "multiday_trade_results.csv"

CANDLE_3PM = dt_time(15, 0)
MAX_HOLD_DAYS = 5

STATUS_HOLDING   = "HOLDING"
STATUS_SL_HIT    = "SL_HIT"
STATUS_T1_HIT    = "T1_HIT"
STATUS_EOD_CLOSE = "EOD_CLOSE"
STATUS_TIME_STOP = "TIME_STOP"
STATUS_REVERSAL  = "REVERSAL"

FINALIZED = {STATUS_SL_HIT, STATUS_T1_HIT, STATUS_EOD_CLOSE, STATUS_TIME_STOP, STATUS_REVERSAL}

MULTIDAY_COLUMNS = [
    "execution_date", "symbol", "signal", "trend",
    "execution_price", "execution_time",
    "entry", "original_sl", "original_t1",
    "sl", "t1", "roll_adjustment",
    "high", "low", "close_3pm_latest",
    "last_checked_time",
    "exit_price", "exit_time", "exit_reason",
    "days_held", "futures_symbol",
    "lot_size", "pnl_points", "profit", "status",
]

_NFO_CACHE:      list | None = None
_LOT_SIZE_CACHE: dict | None = None


# -----------------------------------
# NFO INSTRUMENTS
# -----------------------------------

def _get_nfo_instruments() -> list:
    global _NFO_CACHE
    if _NFO_CACHE is None:
        _NFO_CACHE = get_authenticated_client().instruments("NFO")
    return _NFO_CACHE


def _get_lot_size_map() -> dict:
    global _LOT_SIZE_CACHE
    if _LOT_SIZE_CACHE is not None:
        return _LOT_SIZE_CACHE
    lot_map = {}
    for inst in _get_nfo_instruments():
        if inst.get("segment") == "NFO-FUT":
            name = str(inst.get("name", "")).strip().upper()
            if name and name not in lot_map:
                lot_map[name] = int(inst.get("lot_size", 1))
    _LOT_SIZE_CACHE = lot_map
    return lot_map


# -----------------------------------
# FUTURES HELPERS
# -----------------------------------

def _get_active_futures_symbol(symbol: str) -> str | None:
    futures = [
        i for i in _get_nfo_instruments()
        if i["name"] == symbol and i["segment"] == "NFO-FUT"
    ]
    if not futures:
        return None
    futures = sorted(futures, key=lambda x: x["expiry"])
    today = pd.Timestamp.today().normalize()
    expiry = pd.Timestamp(futures[0]["expiry"]).normalize()
    days_to_expiry = len(pd.bdate_range(today, expiry)) - 1
    if days_to_expiry <= 3 and len(futures) > 1:
        return futures[1]["tradingsymbol"]
    return futures[0]["tradingsymbol"]


def _fetch_futures_daily_close(futures_tradingsymbol: str) -> float | None:
    token = None
    for inst in _get_nfo_instruments():
        if inst.get("tradingsymbol") == futures_tradingsymbol:
            token = int(inst["instrument_token"])
            break
    if token is None:
        LOGGER.warning(f"{futures_tradingsymbol}: Token not found — may have expired")
        return None
    client = get_authenticated_client()
    try:
        records = client.historical_data(
            instrument_token=token,
            from_date=datetime.now() - timedelta(days=5),
            to_date=datetime.now(),
            interval="day",
            continuous=False,
            oi=False,
        )
        if not records:
            return None
        df = pd.DataFrame.from_records(records)
        df["date"] = pd.to_datetime(df["date"])
        return float(df.sort_values("date").iloc[-1]["close"])
    except Exception as exc:
        LOGGER.warning(f"{futures_tradingsymbol}: Daily close fetch failed → {exc}")
        return None


# -----------------------------------
# CSV HELPERS
# -----------------------------------

def _read_multiday() -> pd.DataFrame:
    if not MULTIDAY_PATH.exists():
        return pd.DataFrame(columns=MULTIDAY_COLUMNS)
    df = pd.read_csv(MULTIDAY_PATH)
    for col in MULTIDAY_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    return df[MULTIDAY_COLUMNS]


def _write_multiday(df: pd.DataFrame) -> None:
    df.to_csv(MULTIDAY_PATH, index=False)


# -----------------------------------
# CANDLE HELPERS
# -----------------------------------

def _fetch_candles_since(symbol: str, after_time: pd.Timestamp) -> pd.DataFrame:
    """
    Fetch all 15-min candles strictly after after_time.
    Calculates days needed automatically based on how far back after_time is.
    """
    days_needed = max(2, (pd.Timestamp.now() - after_time).days + 2)
    try:
        data = fetch_historical_data(symbol, interval="15minute", days=days_needed)
    except FetchDataError as exc:
        LOGGER.warning(f"{symbol}: 15-min fetch failed → {exc}")
        return pd.DataFrame()

    if data.empty:
        return pd.DataFrame()

    data["date"] = pd.to_datetime(data["date"]).apply(
        lambda x: x.replace(tzinfo=None) if pd.notna(x) else pd.NaT
    )

    # Only candles strictly after the last checked time
    candles = data[data["date"] > after_time].copy()
    return candles.sort_values("date").reset_index(drop=True)


def _get_3pm_close(candles: pd.DataFrame) -> float | None:
    c = candles[candles["date"].dt.time == CANDLE_3PM]
    return float(c.iloc[-1]["close"]) if not c.empty else None


def _business_days_held(execution_date, as_of_date) -> int:
    start = pd.Timestamp(execution_date).normalize()
    end   = pd.Timestamp(as_of_date).normalize()
    if end < start:
        return 0
    return len(pd.bdate_range(start, end)) - 1


# -----------------------------------
# C1: TIME-STOP (entry-day check)
# -----------------------------------

def _check_time_stop(
    signal: str,
    entry_price: float,
    execution_time: pd.Timestamp,
    new_candles: pd.DataFrame,
) -> bool:
    """
    C1: Exit if the first complete 75-min candle after entry closes against
    the signal direction AND against entry price.

    A 75-min candle = 5 consecutive 15-min candles. We collect only
    same-day candles that started at or after execution_time, then
    group them in sequential blocks of 5.
    """
    if new_candles.empty:
        return False

    same_day = new_candles[
        new_candles["date"].dt.date == execution_time.date()
    ].copy()

    # Only 15-min candles that opened at or after entry (post-execution)
    same_day = same_day[same_day["date"] >= execution_time].reset_index(drop=True)

    if len(same_day) < 5:
        return False

    # First complete 75-min block
    block = same_day.iloc[:5]
    agg_open  = float(block.iloc[0]["open"])
    agg_close = float(block.iloc[-1]["close"])

    if signal == "BUY" and agg_close < agg_open and agg_close < entry_price:
        return True
    if signal == "SELL" and agg_close > agg_open and agg_close > entry_price:
        return True
    return False


# -----------------------------------
# C2: REVERSAL DETECTION (held days ≥ 1)
# -----------------------------------

def _check_reversal(symbol: str, signal: str) -> bool:
    """
    C2: 3-layer Ichimoku reversal check on 75-min data (completed candle only).

    For a SELL trade reversal (price recovering):
      Layer 1 — price re-enters cloud (close > cloud_bottom)
      Layers 2+3 — Tenkan > Kijun AND RSI > 50

    For a BUY trade reversal (price dropping):
      Layer 1 — price re-enters cloud (close < cloud_top)
      Layers 2+3 — Tenkan < Kijun AND RSI < 50

    Only one of L1 or (L2+L3) needs to be true — each is sufficient evidence
    that the original setup has failed.
    """
    try:
        df = fetch_historical_data(symbol, interval="75minute", days=20)
        if df.empty or len(df) < 3:
            return False

        df = apply_all_indicators(df)
        row = df.iloc[-2]  # completed candle

        span_a = row.get("senkou_span_a")
        span_b = row.get("senkou_span_b")
        tenkan = row.get("tenkan_sen")
        kijun  = row.get("kijun_sen")
        rsi    = row.get("rsi")
        close  = row.get("close")

        if any(pd.isna(v) for v in [span_a, span_b, tenkan, kijun, rsi, close]):
            return False

        cloud_top    = max(span_a, span_b)
        cloud_bottom = min(span_a, span_b)

        if signal == "SELL":
            layer1 = close > cloud_bottom
            layer23 = tenkan > kijun and rsi > 50
        else:  # BUY
            layer1 = close < cloud_top
            layer23 = tenkan < kijun and rsi < 50

        return layer1 or layer23

    except Exception as exc:
        LOGGER.warning("%s: Reversal check failed → %s", symbol, exc)
        return False


# -----------------------------------
# MAIN
# -----------------------------------

def run_multiday_tracker(as_of_date=None) -> None:
    """
    Run daily after market close.

    For each ENTERED/TRIGGERED trade:
    - Fetches only 15-min candles after last_checked_time (no re-checking)
    - Accumulates running high/low across all days
    - Logs exact exit_time when SL/T1 is hit
    - Force-exits at 3:00 PM close on 5th business day
    - Applies roll adjustment when futures contract switches
    """
    today = (
        pd.Timestamp(as_of_date).normalize()
        if as_of_date
        else pd.Timestamp.now().normalize()
    )
    today_date = today.date()

    trade_log = _read_trade_log()
    if trade_log.empty:
        print("No trades in trade log.")
        return

    trade_log["execution_time"] = pd.to_datetime(
        trade_log["execution_time"], errors="coerce"
    )

    active_trades = trade_log[
        trade_log["result_status"]
        .astype("string").str.upper().str.strip()
        .isin(["ENTERED", "TRIGGERED"])
    ].dropna(subset=["execution_time"]).copy()

    if active_trades.empty:
        print("No ENTERED/TRIGGERED trades found.")
        return

    multiday     = _read_multiday()
    lot_size_map = _get_lot_size_map()

    print(f"\nMultiday Tracker — {today_date}")
    print("=" * 70)

    updated_rows = []

    for _, trade in active_trades.iterrows():
        symbol          = str(trade["symbol"]).strip().upper()
        signal          = str(trade["signal"]).strip().upper()
        trend           = str(trade.get("trend", "")).strip()
        execution_price = float(trade["execution_price"])
        execution_time  = pd.Timestamp(trade["execution_time"])
        execution_date  = execution_time.date()
        entry           = float(trade["entry"])
        original_sl     = float(trade["sl"])
        original_t1     = float(trade["t1"])
        lot_size        = lot_size_map.get(symbol, 1)

        # -----------------------------------
        # LOAD EXISTING STATE OR INITIALIZE
        # -----------------------------------

        existing = multiday[
            (multiday["symbol"].astype(str).str.upper() == symbol)
            & (
                pd.to_datetime(multiday["execution_time"], errors="coerce")
                .dt.date.apply(str) == str(execution_date)
            )
        ]

        if not existing.empty:
            prev           = existing.iloc[-1]
            current_status = str(prev.get("status") or "").strip().upper()

            if current_status in FINALIZED:
                # Already closed — keep as-is, no reprocessing
                updated_rows.append(prev.to_dict())
                continue

            # Resume HOLDING state
            sl                   = float(prev["sl"])
            t1                   = float(prev["t1"])
            roll_adjustment      = float(prev.get("roll_adjustment") or 0)
            running_high         = float(prev["high"]) if pd.notna(prev.get("high")) else None
            running_low          = float(prev["low"])  if pd.notna(prev.get("low"))  else None
            stored_futures_sym   = str(prev.get("futures_symbol") or "")
            last_checked_time    = pd.to_datetime(prev.get("last_checked_time"), errors="coerce")
            if pd.isna(last_checked_time):
                last_checked_time = execution_time
        else:
            # Brand-new trade
            sl                   = original_sl
            t1                   = original_t1
            roll_adjustment      = 0.0
            running_high         = None
            running_low          = None
            stored_futures_sym   = _get_active_futures_symbol(symbol) or symbol
            last_checked_time    = execution_time

        # -----------------------------------
        # ROLLOVER CHECK + ADJUSTMENT
        # -----------------------------------

        current_futures_sym = _get_active_futures_symbol(symbol) or symbol

        if stored_futures_sym and current_futures_sym != stored_futures_sym:
            LOGGER.info(f"{symbol}: Rollover {stored_futures_sym} → {current_futures_sym}")
            old_close = _fetch_futures_daily_close(stored_futures_sym)
            new_close = _fetch_futures_daily_close(current_futures_sym)

            if old_close is not None and new_close is not None:
                adjustment      = round(new_close - old_close, 2)
                sl              = round(sl + adjustment, 2)
                t1              = round(t1 + adjustment, 2)
                roll_adjustment = round(roll_adjustment + adjustment, 2)
                LOGGER.info(f"{symbol}: Roll +{adjustment} pts → SL={sl} T1={t1}")
            else:
                LOGGER.warning(f"{symbol}: Roll prices unavailable — SL/T1 unchanged")
            stored_futures_sym = current_futures_sym

        # -----------------------------------
        # FETCH NEW CANDLES (strictly after last_checked_time)
        # -----------------------------------

        new_candles = _fetch_candles_since(symbol, last_checked_time)
        days_held   = _business_days_held(execution_date, today_date)

        LOGGER.info(
            f"{symbol}: {len(new_candles)} new candles since {last_checked_time} | days_held={days_held}"
        )

        # -----------------------------------
        # C1: TIME-STOP — entry day only, before walking candles
        # -----------------------------------

        if days_held == 0 and existing.empty:
            if _check_time_stop(signal, entry, execution_time, new_candles):
                last_row = new_candles.iloc[4] if len(new_candles) >= 5 else new_candles.iloc[-1]
                exit_price  = float(last_row["close"])
                exit_reason = STATUS_TIME_STOP
                exit_time   = last_row["date"]
                last_checked_time = exit_time
                LOGGER.info(f"{symbol}: TIME_STOP triggered @ {exit_price}")

                updated_rows.append({
                    "execution_date":    str(execution_date),
                    "symbol":            symbol,
                    "signal":            signal,
                    "trend":             trend,
                    "execution_price":   execution_price,
                    "execution_time":    str(execution_time),
                    "entry":             entry,
                    "original_sl":       original_sl,
                    "original_t1":       original_t1,
                    "sl":                sl,
                    "t1":                t1,
                    "roll_adjustment":   roll_adjustment,
                    "high":              running_high,
                    "low":               running_low,
                    "close_3pm_latest":  None,
                    "last_checked_time": str(last_checked_time),
                    "exit_price":        exit_price,
                    "exit_time":         str(exit_time),
                    "exit_reason":       exit_reason,
                    "days_held":         days_held,
                    "futures_symbol":    stored_futures_sym,
                    "lot_size":          lot_size,
                    "pnl_points":        round((exit_price - execution_price) if signal == "BUY" else (execution_price - exit_price), 2),
                    "profit":            round(((exit_price - execution_price) if signal == "BUY" else (execution_price - exit_price)) * lot_size, 2),
                    "status":            STATUS_TIME_STOP,
                })
                pnl_pts = round((exit_price - execution_price) if signal == "BUY" else (execution_price - exit_price), 2)
                sign = "+" if pnl_pts >= 0 else ""
                print(
                    f"{symbol:<12} | {signal:<4} | TIME_STOP     | "
                    f"Days: {days_held} | Exit: {exit_price} @ {exit_time} | "
                    f"P&L: {sign}{pnl_pts} pts | Profit: {sign}₹{round(pnl_pts * lot_size, 2)}"
                )
                continue

        # -----------------------------------
        # WALK CANDLES — update high/low + check SL/T1
        # -----------------------------------

        exit_price  = None
        exit_reason = None
        exit_time   = None
        close_3pm   = None

        for _, candle in new_candles.iterrows():
            candle_time  = candle["date"]
            candle_high  = float(candle["high"])
            candle_low   = float(candle["low"])
            candle_close = float(candle["close"])

            # Accumulate running high/low
            running_high = max(running_high, candle_high) if running_high is not None else candle_high
            running_low  = min(running_low,  candle_low)  if running_low  is not None else candle_low

            # C3: TRAILING SL TO BREAKEVEN — after running high/low updated
            if signal == "BUY":
                halfway = entry + 0.5 * (t1 - entry)
                if running_high is not None and running_high >= halfway:
                    sl = max(sl, entry)
            elif signal == "SELL":
                halfway = entry - 0.5 * (entry - t1)
                if running_low is not None and running_low <= halfway:
                    sl = min(sl, entry)

            # Track 3PM close
            if candle_time.time() == CANDLE_3PM:
                close_3pm = candle_close

            # Update last checked regardless of outcome
            last_checked_time = candle_time

            # Check SL first then T1
            if signal == "BUY":
                if candle_low <= sl:
                    exit_price  = sl
                    exit_reason = STATUS_SL_HIT
                    exit_time   = candle_time
                    break
                if candle_high >= t1:
                    exit_price  = t1
                    exit_reason = STATUS_T1_HIT
                    exit_time   = candle_time
                    break
            elif signal == "SELL":
                if candle_high >= sl:
                    exit_price  = sl
                    exit_reason = STATUS_SL_HIT
                    exit_time   = candle_time
                    break
                if candle_low <= t1:
                    exit_price  = t1
                    exit_reason = STATUS_T1_HIT
                    exit_time   = candle_time
                    break

        # -----------------------------------
        # C2: REVERSAL DETECTION — held days ≥ 1, no exit yet
        # -----------------------------------

        if exit_price is None and days_held >= 1:
            if _check_reversal(symbol, signal):
                last_close = (
                    float(new_candles.iloc[-1]["close"])
                    if not new_candles.empty
                    else execution_price
                )
                exit_price  = last_close
                exit_reason = STATUS_REVERSAL
                exit_time   = last_checked_time
                LOGGER.info(f"{symbol}: REVERSAL triggered @ {exit_price}")

        # -----------------------------------
        # 5-DAY FORCE EXIT (if no hit)
        # -----------------------------------

        if exit_price is None and days_held >= MAX_HOLD_DAYS:
            # Use today's 3PM close — fetch if we didn't see it above
            if close_3pm is None:
                today_candles = new_candles[new_candles["date"].dt.date == today_date]
                close_3pm = _get_3pm_close(today_candles)

            exit_price  = close_3pm or (
                float(new_candles.iloc[-1]["close"]) if not new_candles.empty
                else execution_price
            )
            exit_reason = STATUS_EOD_CLOSE
            exit_time   = pd.Timestamp.combine(today_date, CANDLE_3PM)

        # -----------------------------------
        # P&L + STATUS
        # -----------------------------------

        if exit_price is not None:
            pnl_points = round(
                (exit_price - execution_price) if signal == "BUY"
                else (execution_price - exit_price),
                2,
            )
            profit = round(pnl_points * lot_size, 2)
            status = exit_reason
            sign   = "+" if pnl_points >= 0 else ""
            print(
                f"{symbol:<12} | {signal:<4} | {exit_reason:<12} | "
                f"Days: {days_held} | Exit: {exit_price} @ {exit_time} | "
                f"P&L: {sign}{pnl_points} pts | Profit: {sign}₹{profit}"
            )
        else:
            pnl_points = None
            profit     = None
            status     = STATUS_HOLDING
            roll_info  = f" | Roll adj: {roll_adjustment:+.2f}" if roll_adjustment else ""
            print(
                f"{symbol:<12} | {signal:<4} | HOLDING       | "
                f"Days: {days_held} | SL: {sl} | T1: {t1} | "
                f"Last checked: {last_checked_time}{roll_info}"
            )

        updated_rows.append({
            "execution_date":    str(execution_date),
            "symbol":            symbol,
            "signal":            signal,
            "trend":             trend,
            "execution_price":   execution_price,
            "execution_time":    str(execution_time),
            "entry":             entry,
            "original_sl":       original_sl,
            "original_t1":       original_t1,
            "sl":                sl,
            "t1":                t1,
            "roll_adjustment":   roll_adjustment,
            "high":              running_high,
            "low":               running_low,
            "close_3pm_latest":  close_3pm,
            "last_checked_time": str(last_checked_time),
            "exit_price":        exit_price,
            "exit_time":         str(exit_time) if exit_time is not None else None,
            "exit_reason":       exit_reason,
            "days_held":         days_held,
            "futures_symbol":    stored_futures_sym,
            "lot_size":          lot_size,
            "pnl_points":        pnl_points,
            "profit":            profit,
            "status":            status,
        })

    if not updated_rows:
        print("No results computed.")
        return

    # -----------------------------------
    # SAVE — replace processed entries, keep unrelated ones
    # -----------------------------------

    processed_keys = {
        (str(r["symbol"]).upper(), str(pd.Timestamp(r["execution_time"]).date()))
        for r in updated_rows
    }

    if not multiday.empty:
        keep = multiday[
            ~multiday.apply(
                lambda r: (
                    str(r.get("symbol", "")).upper(),
                    str(pd.to_datetime(r.get("execution_time", ""), errors="coerce").date()),
                ) in processed_keys,
                axis=1,
            )
        ]
    else:
        keep = pd.DataFrame(columns=MULTIDAY_COLUMNS)

    combined = pd.concat([keep, pd.DataFrame(updated_rows)], ignore_index=True)
    combined = combined.sort_values(["execution_date", "symbol"]).reset_index(drop=True)
    _write_multiday(combined)

    # -----------------------------------
    # SUMMARY
    # -----------------------------------

    finalized = [r for r in updated_rows if r["status"] in FINALIZED and r["profit"] is not None]
    holding   = [r for r in updated_rows if r["status"] == STATUS_HOLDING]

    print("\n" + "=" * 70)
    if finalized:
        total_profit = round(sum(r["profit"] for r in finalized), 2)
        wins  = sum(1 for r in finalized if (r["pnl_points"] or 0) > 0)
        sign  = "+" if total_profit >= 0 else ""
        print(f"Closed today : {len(finalized)}  |  Wins: {wins}  |  Losses: {len(finalized) - wins}")
        print(f"Total P&L    : {sign}₹{total_profit}")
    print(f"Still holding: {len(holding)}")
    print("=" * 70)
    print(f"Saved → {MULTIDAY_PATH.name}")


if __name__ == "__main__":
    import sys
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    run_multiday_tracker(sys.argv[1] if len(sys.argv) > 1 else None)
