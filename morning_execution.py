import os
import time
import logging
from pathlib import Path
from datetime import datetime

import pandas as pd
import requests
from dotenv import load_dotenv

from config import WAIT_MONITOR_END, WAIT_MONITOR_START
from entry_validator import validate_entry
from fetch_data import FetchDataError, fetch_historical_data
from trade_logger import _read_trade_log, _write_trade_log
from utils.market_bias import get_market_biases, should_filter_signal


LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=ENV_PATH, override=False)


# -----------------------------------
# CONFIG
# -----------------------------------

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

CHECK_INTERVAL_SEC = 60
INTRADAY_WINDOW_MIN = 30


# -----------------------------------
# TELEGRAM
# -----------------------------------

def send_telegram(msg: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        LOGGER.warning("Telegram not configured")
        return

    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        requests.post(
            url,
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": msg,
            },
            timeout=5,
        )
    except Exception as exc:
        LOGGER.warning(f"Telegram send failed: {exc}")


# -----------------------------------
# LOAD TRADES
# -----------------------------------

def load_open_trades():
    df = _read_trade_log()

    if df.empty:
        return df.copy()

    # -----------------------------------
    # Normalize date column
    # -----------------------------------
    df["date"] = pd.to_datetime(
        df["date"],
        errors="coerce"
    ).dt.normalize()

    today = pd.Timestamp.now().normalize()

    # -----------------------------------
    # Get last 2 BUSINESS days
    # Handles weekends automatically
    # -----------------------------------
    valid_dates = pd.bdate_range(
        end=today,
        periods=3
    )

    # -----------------------------------
    # Filter OPEN trades for valid days
    # -----------------------------------
    filtered = df[
        (df["date"].isin(valid_dates))
        & (df["result_status"] == "OPEN")
    ].copy()

    return filtered.reset_index(drop=True)

# -----------------------------------
# MARKET DATA HELPERS
# -----------------------------------

def get_open_price(symbol):
    data = fetch_historical_data(symbol, interval="day", days=1)
    if data.empty:
        return None
    return float(data.iloc[-1]["open"])


def get_intraday_last(symbol):
    data = fetch_historical_data(symbol, interval="75minute", days=1)
    if data.empty:
        return None, None
    latest = data.iloc[-1]
    return float(latest["high"]), float(latest["low"])


def get_intraday_close(symbol):
    data = fetch_historical_data(symbol, interval="75minute", days=1)
    if data.empty:
        return None
    return float(data.iloc[-1]["close"])


# -----------------------------------
# RR RECALCULATION
# -----------------------------------

def recalc_rr(signal, open_price, sl, t1):
    if signal == "BUY":
        risk = open_price - sl
        reward = t1 - open_price
    else:
        risk = sl - open_price
        reward = open_price - t1

    if risk <= 0:
        return 0

    return round(reward / risk, 2)


# -----------------------------------
# UPDATE TRADE STATUS
# -----------------------------------

def mark_skipped(trade_log, idx, reason):
    trade_log.at[idx, "result_status"] = "SKIPPED"
    if "skip_reason" in trade_log.columns:
        trade_log.at[idx, "skip_reason"] = reason


def mark_entered(trade_log, idx):
    trade_log.at[idx, "result_status"] = "ENTERED"


def mark_waiting(trade_log, idx):
    trade_log.at[idx, "result_status"] = "WAIT"


def mark_triggered(trade_log, idx):
    trade_log.at[idx, "result_status"] = "TRIGGERED"


def set_execution_details(trade_log, idx, execution_price, execution_time=None):
    if "execution_price" in trade_log.columns:
        trade_log.at[idx, "execution_price"] = execution_price

    if "execution_time" in trade_log.columns:
        '''trade_log.at[idx, "execution_time"] = (
            execution_time if execution_time is not None else pd.Timestamp.now()
        )'''
        ts = execution_time if execution_time is not None else pd.Timestamp.now()

        # 🔥 FIX: normalize to seconds
        ts = pd.to_datetime(ts).floor("s")

        trade_log.at[idx, "execution_time"] = ts


def _today_symbol_mask(trade_log, symbol, date=None, status=None):
    trade_date = pd.Timestamp(date).normalize() if date is not None else pd.Timestamp.now().normalize()
    mask = (
        (trade_log["symbol"] == str(symbol).strip().upper())
        & (trade_log["date"] == trade_date)
    )

    if status is not None:
        mask = mask & (
            trade_log["result_status"]
            .astype("string")
            .str.upper()
            .str.strip()
            == str(status).strip().upper()
        )

    return mask


def _format_trade_levels(row) -> str:
    return (
        f"Entry: {row['entry']}\n"
        f"SL: {row['sl']}\n"
        f"T1: {row['t1']}\n"
        f"T2: {row['t2']}"
    )


# -----------------------------------
# NEW HELPER (ADD THIS)
# -----------------------------------

def get_live_price(symbol):
    data = fetch_historical_data(symbol, interval="75minute", days=1)
    if data.empty:
        return None
    return float(data.iloc[-1]["close"])


# -----------------------------------
# MAIN VALIDATION (UPDATED)
# -----------------------------------

def validate_and_act():
    trades = load_open_trades()

    if trades.empty:
        print("No trades today.")
        return

    print("\n===== MORNING EXECUTION =====\n")

    # A1/A2/A3/A4 — fetch live market bias at execution time (9:15 AM)
    try:
        biases = get_market_biases()
        print(f"Market biases: { {k: v for k, v in biases.items()} }\n")
    except Exception as exc:
        LOGGER.warning("Market bias fetch failed — no filtering applied: %s", exc)
        biases = {idx: "NEUTRAL" for idx in ["NIFTY", "BANKNIFTY", "FINNIFTY", "NIFTYNXT50", "MIDCPNIFTY"]}

    wait_trades = []
    trade_log = _read_trade_log()

    for _, row in trades.iterrows():
        symbol = row["symbol"]
        signal = row["signal"]
        grade  = str(row.get("setup_grade", "B")).strip().upper()

        # A1/A2/A3/A4 bias gate — skip before fetching live price
        if should_filter_signal(symbol, signal, grade, biases):
            trade_date = row["date"]
            mask = _today_symbol_mask(trade_log, symbol, date=trade_date, status="OPEN")
            trade_log.loc[mask, "result_status"] = "SKIPPED"
            if "skip_reason" in trade_log.columns:
                trade_log.loc[mask, "skip_reason"] = "Bias filtered"
            trade_log.loc[mask, "execution_time"] = pd.Timestamp.now().floor("s")
            print(f"{symbol} | {signal}")
            print(f"SKIP -> Bias filtered (index bias opposes {signal})")
            print("-" * 40)
            send_telegram(f"SKIP {symbol} | Bias filtered ({signal} vs market direction)")
            continue

        try:
            current_price = get_live_price(symbol)
        except FetchDataError:
            LOGGER.warning(f"{symbol}: Live price fetch failed")
            continue

        if current_price is None:
            continue

        rr = recalc_rr(signal, current_price, row["sl"], row["t1"])

        result = validate_entry(
            signal=signal,
            entry=row["entry"],
            sl=row["sl"],
            t1=row["t1"],
            open_price=current_price,  # now live price
        )

        action = result["action"]
        reason = result["reason"]

        print(f"{symbol} | {signal}")
        print(f"Price: {current_price} | RR: {rr}")
        print(f"{action} -> {reason}")
        print("-" * 40)

        # PAPER-ONLY: log what the Rebuild-v1 momentum filter WOULD decide.
        # Pure observability for forward out-of-sample validation — never affects live.
        try:
            from paper_gate import evaluate as _paper_eval
            _pg = _paper_eval(symbol, signal, live_action=action)
            print(f"[PAPER] rebuild gate: {_pg['gate_action']}"
                  + (f" ({_pg['reasons']})" if _pg["reasons"] else ""))
        except Exception as _pg_exc:
            LOGGER.warning("paper gate failed (ignored): %s", _pg_exc)

        trade_date = row["date"]

        if action == "ENTER":
            mask = _today_symbol_mask(trade_log, symbol, date=trade_date, status="OPEN")
            trade_log.loc[mask, "result_status"] = "ENTERED"
            trade_log.loc[mask, "execution_price"] = current_price
            trade_log.loc[mask, "execution_time"] = pd.Timestamp.now().floor("s")
            send_telegram(
                f"ENTER {symbol} ({signal})\n"
                f"Price: {current_price}\n"
                f"RR: {rr}\n"
                f"{_format_trade_levels(row)}"
            )

        elif action == "SKIP":
            mask = _today_symbol_mask(trade_log, symbol, date=trade_date, status="OPEN")
            trade_log.loc[mask, "result_status"] = "SKIPPED"
            if "skip_reason" in trade_log.columns:
                trade_log.loc[mask, "skip_reason"] = reason
            trade_log.loc[mask, "execution_price"] = current_price
            trade_log.loc[mask, "execution_time"] = pd.Timestamp.now().floor("s")
            send_telegram(f"SKIP {symbol}\nReason: {reason}")

        elif action == "WAIT":
            mask = _today_symbol_mask(trade_log, symbol, date=trade_date, status="OPEN")
            trade_log.loc[mask, "result_status"] = "WAIT"
            send_telegram(f"WAIT {symbol} | Monitoring...")

            wait_trades.append({
                "symbol": symbol,
                "signal": signal,
                "entry": row["entry"],
                "sl": row["sl"],
                "t1": row["t1"],
                "t2": row["t2"],
                "date": trade_date,
            })

    _write_trade_log(trade_log)

    if wait_trades:
        monitor_wait_trades(wait_trades)


# -----------------------------------
# WAIT TRADE MONITORING (UPDATED PART)
# -----------------------------------

def _finalize_wait_trades(wait_trades: list, reason: str):
    if not wait_trades:
        return
    trade_log = _read_trade_log()
    updated = False
    for trade in wait_trades:
        symbol = trade["symbol"]
        mask = _today_symbol_mask(trade_log, symbol, date=trade.get("date"), status="WAIT")
        if mask.any():
            trade_log.loc[mask, "result_status"] = "SKIPPED"
            if "skip_reason" in trade_log.columns:
                trade_log.loc[mask, "skip_reason"] = reason
            updated = True
            send_telegram(f"SKIPPED {symbol} | {reason}")
    if updated:
        _write_trade_log(trade_log)


def monitor_wait_trades(wait_trades: list):
    if not wait_trades:
        return

    print(f"\nMonitoring {len(wait_trades)} WAIT trades...\n")

    start_time = time.time()
    MAX_DURATION = 45 * 60
    intraday_cache = {}

    while wait_trades:
        now = datetime.now().time()

        if (time.time() - start_time) > MAX_DURATION:
            print("Failsafe triggered -> closing remaining trades")
            _finalize_wait_trades(wait_trades, "45-min monitoring window expired")
            return

        if now < WAIT_MONITOR_START:
            time.sleep(CHECK_INTERVAL_SEC)
            continue

        if now >= WAIT_MONITOR_END:
            print(f"{WAIT_MONITOR_END.strftime('%H:%M')} reached -> closing remaining trades")
            _finalize_wait_trades(wait_trades, f"No breakout by {WAIT_MONITOR_END.strftime('%H:%M')}")
            return

        intraday_cache.clear()

        resolved_positions = []
        trade_log = _read_trade_log()
        trade_log_updated = False
        alerts_to_send = []

        for position, trade in enumerate(list(wait_trades)):
            symbol = trade["symbol"]
            signal = trade["signal"]

            mask = _today_symbol_mask(trade_log, symbol, date=trade.get("date"), status="WAIT")

            if not mask.any():
                resolved_positions.append(position)
                continue

            try:
                if symbol not in intraday_cache:
                    intraday_cache[symbol] = fetch_historical_data(
                        symbol,
                        interval="75minute",
                        days=1
                    )

                data = intraday_cache[symbol]

            except Exception as exc:
                LOGGER.warning(f"{symbol}: Data fetch failed in monitor → {exc}")
                continue

            if data.empty:
                continue

            curr = data.iloc[-1]

            current_high = float(curr["high"])
            current_low = float(curr["low"])

            # -------------------------------
            # BREAKOUT WITH RR VALIDATION
            # -------------------------------

            if signal == "BUY" and current_high >= trade["entry"]:

                current_price = current_high
                rr = recalc_rr(signal, current_price, trade["sl"], trade["t1"])

                if rr < 1.2:
                    continue

                trade_log.loc[mask, "result_status"] = "TRIGGERED"
                trade_log.loc[mask, "execution_price"] = current_price
                trade_log.loc[mask, "execution_time"] = pd.Timestamp.now()

                trade_log_updated = True

                alerts_to_send.append((
                    f"BUY TRIGGER {symbol}\n"
                    f"Price: {current_price}\n"
                    f"RR: {rr}\n"
                    f"Entry: {trade['entry']}\n"
                    f"SL: {trade['sl']}\n"
                    f"T1: {trade['t1']}\n"
                    f"T2: {trade['t2']}",
                    f"{symbol}: BUY breakout"
                ))

                resolved_positions.append(position)

            elif signal == "SELL" and current_low <= trade["entry"]:

                current_price = current_low
                rr = recalc_rr(signal, current_price, trade["sl"], trade["t1"])

                if rr < 1.2:
                    continue

                trade_log.loc[mask, "result_status"] = "TRIGGERED"
                trade_log.loc[mask, "execution_price"] = current_price
                trade_log.loc[mask, "execution_time"] = pd.Timestamp.now()

                trade_log_updated = True

                alerts_to_send.append((
                    f"SELL TRIGGER {symbol}\n"
                    f"Price: {current_price}\n"
                    f"RR: {rr}\n"
                    f"Entry: {trade['entry']}\n"
                    f"SL: {trade['sl']}\n"
                    f"T1: {trade['t1']}\n"
                    f"T2: {trade['t2']}",
                    f"{symbol}: SELL breakdown"
                ))

                resolved_positions.append(position)

        if trade_log_updated:
            _write_trade_log(trade_log)

        for telegram_msg, console_msg in alerts_to_send:
            send_telegram(telegram_msg)
            print(console_msg)

        for pos in reversed(resolved_positions):
            wait_trades.pop(pos)

        if wait_trades:
            symbols = [t["symbol"] for t in wait_trades]
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Monitoring: {', '.join(symbols)} | next check in {CHECK_INTERVAL_SEC}s")
            time.sleep(CHECK_INTERVAL_SEC)

    print("All WAIT trades resolved.")

# -----------------------------------
# LEGACY SINGLE-TRADE MONITORING
# -----------------------------------

def monitor_intraday(symbol, signal, row, idx):
    start_time = time.time()
    entry = row["entry"]

    print(f"{symbol}: Monitoring intraday...")

    while (time.time() - start_time) < (INTRADAY_WINDOW_MIN * 60):
        now = datetime.now().time()

        if now >= WAIT_MONITOR_END:
            print(
                f"{symbol}: Skipped (No breakout till {WAIT_MONITOR_END.strftime('%H:%M')})"
            )
            trade_log = _read_trade_log()
            mark_skipped(
                trade_log,
                idx,
                f"No breakout till {WAIT_MONITOR_END.strftime('%H:%M')}"
            )
            try:
                intraday_close = get_intraday_close(symbol)
            except FetchDataError:
                intraday_close = None

            if intraday_close is not None:
                set_execution_details(
                    trade_log,
                    idx,
                    execution_price=intraday_close,
                    execution_time=pd.Timestamp.now()
                )
            _write_trade_log(trade_log)
            send_telegram(
                f"SKIPPED {symbol} | No breakout till {WAIT_MONITOR_END.strftime('%H:%M')}"
            )
            return

        try:
            high, low = get_intraday_last(symbol)
        except FetchDataError:
            time.sleep(CHECK_INTERVAL_SEC)
            continue

        if high is None or low is None:
            time.sleep(CHECK_INTERVAL_SEC)
            continue

        if signal == "BUY" and high >= entry:
            trade_log = _read_trade_log()
            mark_triggered(trade_log, idx)
            _write_trade_log(trade_log)
            send_telegram(f"BUY TRIGGER {symbol}")
            print(f"{symbol}: BUY breakout triggered")
            return

        if signal == "SELL" and low <= entry:
            trade_log = _read_trade_log()
            mark_triggered(trade_log, idx)
            _write_trade_log(trade_log)
            send_telegram(f"SELL TRIGGER {symbol}")
            print(f"{symbol}: SELL breakdown triggered")
            return

        time.sleep(CHECK_INTERVAL_SEC)

    print(f"{symbol}: No breakout in time window -> skipped")
    trade_log = _read_trade_log()
    mark_skipped(trade_log, idx, "No breakout in monitoring window")
    try:
        intraday_close = get_intraday_close(symbol)
    except FetchDataError:
        intraday_close = None

    if intraday_close is not None:
        set_execution_details(
            trade_log,
            idx,
            execution_price=intraday_close,
            execution_time=pd.Timestamp.now()
        )
    _write_trade_log(trade_log)

# -----------------------------------
# ENTRY POINT
# -----------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    validate_and_act()
