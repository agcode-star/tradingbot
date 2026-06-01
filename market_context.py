"""
Fetches daily market context — index futures % change and India VIX % change —
and appends alongside trade summary to market_context.csv.

Run after EOD analysis:
    python market_context.py            # today
    python market_context.py 2026-05-14 # specific date
"""
import logging
import sys
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path

import pandas as pd

from kite_login import get_authenticated_client
from utils.futures_mapper import get_active_future_symbol

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
MARKET_CONTEXT_PATH = BASE_DIR / "market_context.csv"
EOD_SUMMARY_PATH    = BASE_DIR / "eod_daily_summary.csv"

VIX_TOKEN    = 264969
VIX_SYMBOL   = "INDIA VIX"
MARKET_OPEN  = dt_time(9, 15)
MARKET_CLOSE = dt_time(15, 15)

INDICES = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"]

MARKET_CONTEXT_COLUMNS = [
    "date",
    "nifty_prev_close",      "nifty_first_candle",      "nifty_pct_change",      "nifty_direction",      "nifty_close_315pm",      "nifty_close_direction",
    "banknifty_prev_close",  "banknifty_first_candle",  "banknifty_pct_change",  "banknifty_direction",  "banknifty_close_315pm",  "banknifty_close_direction",
    "finnifty_prev_close",   "finnifty_first_candle",   "finnifty_pct_change",   "finnifty_direction",   "finnifty_close_315pm",   "finnifty_close_direction",
    "midcpnifty_prev_close", "midcpnifty_first_candle", "midcpnifty_pct_change", "midcpnifty_direction", "midcpnifty_close_315pm", "midcpnifty_close_direction",
    "niftynxt50_prev_close", "niftynxt50_first_candle", "niftynxt50_pct_change", "niftynxt50_direction", "niftynxt50_close_315pm", "niftynxt50_close_direction",
    "vix_prev_close",        "vix_first_candle",        "vix_pct_change",        "vix_direction",        "vix_close_315pm",        "vix_close_direction",
    "total_trades", "wins", "losses", "total_profit", "total_profit_315",
]

_NFO_CACHE: list | None = None


def _get_nfo_instruments(client) -> list:
    global _NFO_CACHE
    if _NFO_CACHE is None:
        _NFO_CACHE = client.instruments("NFO")
    return _NFO_CACHE


def _get_index_futures_token(index_name: str, client) -> int | None:
    instruments = _get_nfo_instruments(client)
    futures = [
        i for i in instruments
        if str(i.get("name", "")).upper() == index_name.upper()
        and i.get("segment") == "NFO-FUT"
    ]
    if not futures:
        LOGGER.warning(f"{index_name}: No futures found in NFO instruments")
        return None

    futures = sorted(futures, key=lambda x: x["expiry"])
    today = pd.Timestamp.today().normalize()
    expiry = pd.Timestamp(futures[0]["expiry"]).normalize()
    days_to_expiry = len(pd.bdate_range(today, expiry)) - 1

    contract = futures[1] if days_to_expiry <= 3 and len(futures) > 1 else futures[0]
    LOGGER.info(f"{index_name}: Using {contract['tradingsymbol']} (expiry {contract['expiry']})")
    return int(contract["instrument_token"])


def _fetch_15min_candles(token: int, label: str, client, target_date: pd.Timestamp) -> pd.DataFrame:
    days_back = max(5, (pd.Timestamp.now() - target_date).days + 3)
    try:
        records = client.historical_data(
            instrument_token=token,
            from_date=datetime.now() - timedelta(days=days_back),
            to_date=datetime.now(),
            interval="15minute",
            continuous=False,
            oi=False,
        )
    except Exception as exc:
        LOGGER.warning(f"{label}: Historical data fetch failed → {exc}")
        return pd.DataFrame()

    if not records:
        return pd.DataFrame()

    df = pd.DataFrame.from_records(records)
    df["date"] = pd.to_datetime(df["date"]).apply(
        lambda x: x.replace(tzinfo=None) if pd.notna(x) else pd.NaT
    )
    return df.sort_values("date").reset_index(drop=True)


def _get_prev_close_and_first_candle(
    df: pd.DataFrame, target_date: pd.Timestamp
) -> tuple[float | None, float | None]:
    target = target_date.date()

    # Previous trading day close — last candle before target date
    prev_candles = df[df["date"].dt.date < target]
    if prev_candles.empty:
        return None, None
    prev_close = float(prev_candles.iloc[-1]["close"])

    # First candle of target date — 9:15 AM open candle close
    today_candles = df[df["date"].dt.date == target]
    first_candles = today_candles[today_candles["date"].dt.time == MARKET_OPEN]
    if first_candles.empty:
        # fallback to first available candle of that day
        first_candles = today_candles
    if first_candles.empty:
        return prev_close, None

    first_candle_close = float(first_candles.iloc[0]["close"])
    return prev_close, first_candle_close


def _get_close_315(df: pd.DataFrame, target_date: pd.Timestamp) -> float | None:
    target = target_date.date()
    today_candles = df[df["date"].dt.date == target]
    close_candles = today_candles[today_candles["date"].dt.time == MARKET_CLOSE]
    if not close_candles.empty:
        return float(close_candles.iloc[-1]["close"])
    # fallback to last candle of that day
    if not today_candles.empty:
        return float(today_candles.iloc[-1]["close"])
    return None


def _pct_change(prev: float, current: float) -> float:
    return round((current - prev) / prev * 100, 2)


def _direction(pct: float | None) -> str:
    if pct is None:
        return ""
    return "UP" if pct > 0 else "DOWN" if pct < 0 else "FLAT"


def _read_market_context() -> pd.DataFrame:
    if not MARKET_CONTEXT_PATH.exists():
        return pd.DataFrame(columns=MARKET_CONTEXT_COLUMNS)
    df = pd.read_csv(MARKET_CONTEXT_PATH)
    for col in MARKET_CONTEXT_COLUMNS:
        if col not in df.columns:
            df[col] = pd.NA
    return df[MARKET_CONTEXT_COLUMNS]


def _load_summary_for_date(date_str: str) -> dict:
    empty = {"total_trades": 0, "wins": 0, "losses": 0, "total_profit": None, "total_profit_315": None}
    if not EOD_SUMMARY_PATH.exists():
        return empty
    summary = pd.read_csv(EOD_SUMMARY_PATH)
    row = summary[summary["date"] == date_str]
    if row.empty:
        return empty
    r = row.iloc[0]
    return {
        "total_trades":    int(r.get("total_trades", 0)),
        "wins":            int(r.get("wins", 0)),
        "losses":          int(r.get("losses", 0)),
        "total_profit":    r.get("total_profit"),
        "total_profit_315": r.get("total_profit_315"),
    }


def run_market_context(trade_date=None) -> None:
    target_date = (
        pd.Timestamp(trade_date).normalize()
        if trade_date
        else pd.Timestamp.now().normalize()
    )
    date_str = str(target_date.date())

    client = get_authenticated_client()
    row = {"date": date_str}

    print(f"\nMarket Context — {date_str}")
    print("=" * 70)

    # -----------------------------------
    # INDEX FUTURES
    # -----------------------------------
    for index in INDICES:
        key = index.lower()
        token = _get_index_futures_token(index, client)

        if token is None:
            row[f"{key}_prev_close"]   = None
            row[f"{key}_first_candle"] = None
            row[f"{key}_pct_change"]   = None
            row[f"{key}_direction"]    = None
            continue

        df = _fetch_15min_candles(token, index, client, target_date)
        prev_close, first_candle = _get_prev_close_and_first_candle(df, target_date)
        close_315pm = _get_close_315(df, target_date)

        pct       = _pct_change(prev_close, first_candle) if prev_close and first_candle else None
        direction = _direction(pct)
        close_pct = _pct_change(prev_close, close_315pm) if prev_close and close_315pm else None
        close_dir = _direction(close_pct)

        row[f"{key}_prev_close"]       = prev_close
        row[f"{key}_first_candle"]     = first_candle
        row[f"{key}_pct_change"]       = pct
        row[f"{key}_direction"]        = direction
        row[f"{key}_close_315pm"]      = close_315pm
        row[f"{key}_close_direction"]  = close_dir

        sign    = "+" if pct and pct >= 0 else ""
        csign   = "+" if close_pct and close_pct >= 0 else ""
        reversal = " *** REVERSAL ***" if direction and close_dir and direction != close_dir and close_dir != "FLAT" else ""
        print(f"{index:<15} | Prev: {prev_close} | Open: {first_candle} ({sign}{pct}%) {direction} | Close: {close_315pm} ({csign}{close_pct}%) {close_dir}{reversal}")

    # -----------------------------------
    # INDIA VIX
    # -----------------------------------
    vix_df = _fetch_15min_candles(VIX_TOKEN, VIX_SYMBOL, client, target_date)
    vix_prev, vix_first = _get_prev_close_and_first_candle(vix_df, target_date)
    vix_close_315pm = _get_close_315(vix_df, target_date)
    vix_pct       = _pct_change(vix_prev, vix_first) if vix_prev and vix_first else None
    vix_dir       = _direction(vix_pct)
    vix_close_pct = _pct_change(vix_prev, vix_close_315pm) if vix_prev and vix_close_315pm else None
    vix_close_dir = _direction(vix_close_pct)

    row["vix_prev_close"]      = vix_prev
    row["vix_first_candle"]    = vix_first
    row["vix_pct_change"]      = vix_pct
    row["vix_direction"]       = vix_dir
    row["vix_close_315pm"]     = vix_close_315pm
    row["vix_close_direction"] = vix_close_dir

    sign     = "+" if vix_pct and vix_pct >= 0 else ""
    csign    = "+" if vix_close_pct and vix_close_pct >= 0 else ""
    reversal = " *** REVERSAL ***" if vix_dir and vix_close_dir and vix_dir != vix_close_dir and vix_close_dir != "FLAT" else ""
    print(f"{'INDIA VIX':<15} | Prev: {vix_prev} | Open: {vix_first} ({sign}{vix_pct}%) {vix_dir} | Close: {vix_close_315pm} ({csign}{vix_close_pct}%) {vix_close_dir}{reversal}")

    # -----------------------------------
    # TRADE SUMMARY
    # -----------------------------------
    summary = _load_summary_for_date(date_str)
    row.update(summary)

    print(f"\nTrade Summary  | Trades: {summary['total_trades']} | Wins: {summary['wins']} | Losses: {summary['losses']} | Profit: ₹{summary['total_profit']} | 3:15 Profit: ₹{summary['total_profit_315']}")

    # -----------------------------------
    # SAVE
    # -----------------------------------
    existing = _read_market_context()
    existing = existing[existing["date"] != date_str]
    combined = pd.concat([existing, pd.DataFrame([row])], ignore_index=True)
    combined = combined.sort_values("date").reset_index(drop=True)
    combined.to_csv(MARKET_CONTEXT_PATH, index=False)

    print("\n" + "=" * 70)
    print(f"Saved → {MARKET_CONTEXT_PATH.name}")


if __name__ == "__main__":
    run_market_context(sys.argv[1] if len(sys.argv) > 1 else None)
