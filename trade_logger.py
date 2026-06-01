from pathlib import Path
import logging
import pandas as pd

from fetch_data import FetchDataError, fetch_historical_data


LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
TRADE_LOG_PATH = BASE_DIR / "trade_log.csv"

TRADE_LOG_COLUMNS = [
    "date",
    "timestamp",
    "symbol",
    "signal",
    "entry",
    "sl",
    "t1",
    "t2",
    "trend",
    "result_status",
    "skip_reason",
    "execution_price",
    "execution_time",
]

VALID_SIGNALS = {"BUY", "SELL"}

RESULT_STATUS_OPEN = "OPEN"
RESULT_STATUS_WIN = "WIN"
RESULT_STATUS_LOSS = "LOSS"


class TradeLoggerError(Exception):
    """Raised when a trade cannot be logged safely."""


# -----------------------------------
# FILE HANDLING
# -----------------------------------

def _ensure_trade_log_file() -> None:
    if TRADE_LOG_PATH.exists():
        return

    pd.DataFrame(columns=TRADE_LOG_COLUMNS).to_csv(
        TRADE_LOG_PATH,
        index=False
    )


def _read_trade_log() -> pd.DataFrame:
    _ensure_trade_log_file()

    trade_log = pd.read_csv(TRADE_LOG_PATH)

    # Ensure all columns exist
    for column in TRADE_LOG_COLUMNS:
        if column not in trade_log.columns:
            trade_log[column] = pd.NA

    trade_log = trade_log[TRADE_LOG_COLUMNS].copy()

    # Normalize
    trade_log["date"] = pd.to_datetime(
        trade_log["date"],
        errors="coerce"
    ).dt.normalize()

    trade_log["timestamp"] = pd.to_datetime(
        trade_log["timestamp"],
        format="%Y-%m-%d %H:%M:%S",
        errors="coerce"
    )

    trade_log["symbol"] = (
        trade_log["symbol"]
        .astype("string")
        .str.upper()
        .str.strip()
    )

    trade_log["signal"] = (
        trade_log["signal"]
        .astype("string")
        .str.upper()
        .str.strip()
    )

    trade_log["trend"] = trade_log["trend"].astype("string")

    trade_log["result_status"] = (
        trade_log["result_status"]
        .astype("string")
        .str.upper()
        .str.strip()
    )

    trade_log["skip_reason"] = (
        trade_log["skip_reason"]
        .astype("string")
    )

    trade_log["execution_price"] = pd.to_numeric(
        trade_log["execution_price"],
        errors="coerce"
    )

    trade_log["execution_time"] = pd.to_datetime(
        trade_log["execution_time"],
        format="%Y-%m-%d %H:%M:%S",
        errors="coerce"
    )

    for column in ["entry", "sl", "t1", "t2"]:
        trade_log[column] = pd.to_numeric(
            trade_log[column],
            errors="coerce"
        )

    return trade_log


def _write_trade_log(trade_log: pd.DataFrame) -> None:
    output = trade_log.copy()

    output["date"] = pd.to_datetime(
        output["date"],
        errors="coerce"
    ).dt.strftime("%Y-%m-%d")

    output["timestamp"] = pd.to_datetime(
        output["timestamp"],
        format="%Y-%m-%d %H:%M:%S",
        errors="coerce"
    ).dt.strftime("%Y-%m-%d %H:%M:%S")

    output["execution_time"] = pd.to_datetime(
        output["execution_time"],
        format="%Y-%m-%d %H:%M:%S",
        errors="coerce"
    ).dt.strftime("%Y-%m-%d %H:%M:%S")

    output.to_csv(
        TRADE_LOG_PATH,
        index=False
    )


# -----------------------------------
# VALIDATION
# -----------------------------------

def _validate_trade_levels(trade_levels: dict) -> dict:
    if not isinstance(trade_levels, dict):
        raise TradeLoggerError("trade_levels must be a dictionary.")

    required_keys = ["entry", "sl", "t1", "t2"]

    missing_keys = [
        key for key in required_keys
        if key not in trade_levels
    ]

    if missing_keys:
        raise TradeLoggerError(
            f"Missing trade level keys: {', '.join(missing_keys)}"
        )

    validated = {}

    for key in required_keys:
        value = pd.to_numeric(
            pd.Series([trade_levels[key]]),
            errors="coerce"
        ).iloc[0]

        if pd.isna(value):
            raise TradeLoggerError(f"Invalid value for {key}")

        validated[key] = float(value)

    return validated


# -----------------------------------
# LOG TRADE
# -----------------------------------

def log_trade(trade: dict):
    """
    Log a BUY or SELL trade into trade_log.csv.
    Prevent duplicates (symbol + date).
    """

    if not isinstance(trade, dict):
        raise TradeLoggerError("trade must be a dictionary.")

    symbol = str(trade.get("symbol", "")).strip().upper()
    signal = str(trade.get("signal", "")).strip().upper()
    trend = str(trade.get("trend", "")).strip()
    trade_levels = trade.get("trade_levels")

    if not symbol:
        raise TradeLoggerError("Symbol is required.")

    if signal not in VALID_SIGNALS:
        raise TradeLoggerError("Only BUY or SELL allowed.")

    validated_levels = _validate_trade_levels(trade_levels)

    now = pd.Timestamp.now()
    trade_date = now.normalize()

    trade_log = _read_trade_log()

    duplicate_mask = (
        (trade_log["symbol"] == symbol)
        & (trade_log["date"] == trade_date)
    )

    if duplicate_mask.any():
        LOGGER.info(f"{symbol}: Trade already logged for today")
        return

    new_row = pd.DataFrame([{
        "date": trade_date,
        "timestamp": now,
        "symbol": symbol,
        "signal": signal,
        "entry": validated_levels["entry"],
        "sl": validated_levels["sl"],
        "t1": validated_levels["t1"],
        "t2": validated_levels["t2"],
        "trend": trend,
        "result_status": RESULT_STATUS_OPEN,
        "skip_reason": pd.NA,
        "execution_price": pd.NA,
        "execution_time": pd.NaT,
    }])

    trade_log = pd.concat([trade_log, new_row], ignore_index=True)

    trade_log = trade_log.sort_values(
        ["date", "symbol"]
    ).reset_index(drop=True)

    _write_trade_log(trade_log)


# -----------------------------------
# UPDATE TRADE RESULTS
# -----------------------------------

def update_trade_results() -> None:
    """
    Update OPEN trades using 75-min data.

    BUY:
    - LOSS if low <= SL
    - WIN  if high >= T1

    SELL:
    - LOSS if high >= SL
    - WIN  if low <= T1
    """

    trade_log = _read_trade_log()

    if trade_log.empty:
        return

    open_mask = trade_log["result_status"] == RESULT_STATUS_OPEN

    if not open_mask.any():
        return

    for idx, row in trade_log[open_mask].iterrows():

        symbol = str(row["symbol"]).strip().upper()
        signal = str(row["signal"]).strip().upper()

        if not symbol or signal not in VALID_SIGNALS:
            continue

        try:
            data = fetch_historical_data(
                symbol=symbol,
                interval="75minute",
                days=5
            )
        except FetchDataError:
            LOGGER.warning(f"{symbol}: Data fetch failed")
            continue
        except Exception as e:
            LOGGER.warning(f"{symbol}: Unexpected error {e}")
            continue

        if data.empty:
            continue

        latest = data.iloc[-1]

        high = pd.to_numeric(pd.Series([latest.get("high")]), errors="coerce").iloc[0]
        low = pd.to_numeric(pd.Series([latest.get("low")]), errors="coerce").iloc[0]
        sl = pd.to_numeric(pd.Series([row["sl"]]), errors="coerce").iloc[0]
        t1 = pd.to_numeric(pd.Series([row["t1"]]), errors="coerce").iloc[0]

        if pd.isna(high) or pd.isna(low) or pd.isna(sl) or pd.isna(t1):
            continue

        # -----------------------------------
        # CORRECT ORDER: SL FIRST
        # -----------------------------------

        if signal == "BUY":
            if low <= sl:
                trade_log.at[idx, "result_status"] = RESULT_STATUS_LOSS
            elif high >= t1:
                trade_log.at[idx, "result_status"] = RESULT_STATUS_WIN

        elif signal == "SELL":
            if high >= sl:
                trade_log.at[idx, "result_status"] = RESULT_STATUS_LOSS
            elif low <= t1:
                trade_log.at[idx, "result_status"] = RESULT_STATUS_WIN

    _write_trade_log(trade_log)
