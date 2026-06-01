import pandas as pd


REQUIRED_COLUMNS = ["high", "low", "close", "kijun_sen"]
BUFFER_PERCENT = 0.001
ROUND_DIGITS = 2
MAX_RISK_PCT = 0.05  # 5% cap


class TradeLevelsError(Exception):
    """Raised when trade levels cannot be calculated safely."""


def _validate_input_dataframe(df_75min: pd.DataFrame) -> pd.DataFrame:
    if df_75min is None or not isinstance(df_75min, pd.DataFrame):
        raise TradeLevelsError("df_75min must be a pandas DataFrame.")

    missing_columns = [
        column for column in REQUIRED_COLUMNS
        if column not in df_75min.columns
    ]
    if missing_columns:
        raise TradeLevelsError(
            f"Missing required columns: {', '.join(missing_columns)}"
        )

    validated = df_75min.copy()

    for column in REQUIRED_COLUMNS:
        validated[column] = pd.to_numeric(
            validated[column],
            errors="coerce"
        )

    validated = validated.dropna(subset=["high", "low", "close"])
    if validated.empty:
        raise TradeLevelsError(
            "df_75min does not contain enough valid candle data."
        )

    if len(validated) < 3:
        raise TradeLevelsError(
            "At least 3 valid candles are required to calculate trade levels."
        )

    return validated.reset_index(drop=True)


def _round_level(value: float) -> float:
    return round(float(value), ROUND_DIGITS)


def calculate_trade_levels(df_75min, signal: str, atr: float = None) -> dict:
    """
    Calculate entry, stop loss, and targets for BUY or SELL setups.

    Returns:
    {
        "entry": float,
        "sl": float,
        "t1": float,
        "t2": float,
        "risk": float,
        "rr_1": 2,
        "rr_2": 3
    }
    """

    validated = _validate_input_dataframe(df_75min)

    normalized_signal = str(signal).strip().upper()
    if normalized_signal not in {"BUY", "SELL"}:
        raise TradeLevelsError("signal must be either 'BUY' or 'SELL'.")

    latest = validated.iloc[-1]
    recent_candles = validated.tail(3)

    latest_close = latest["close"]
    latest_kijun = latest["kijun_sen"]

    if pd.isna(latest_kijun):
        raise TradeLevelsError("Latest kijun_sen value is missing.")

    # -----------------------------------
    # Direction Validation
    # -----------------------------------

    if normalized_signal == "BUY" and latest_close < latest_kijun:
        raise TradeLevelsError("Invalid BUY: price below Kijun")

    if normalized_signal == "SELL" and latest_close > latest_kijun:
        raise TradeLevelsError("Invalid SELL: price above Kijun")

    # -----------------------------------
    # Buffer Calculation (based on breakout level)
    # -----------------------------------

    if normalized_signal == "BUY":
        buffer_amount = latest["high"] * BUFFER_PERCENT
    else:
        buffer_amount = latest["low"] * BUFFER_PERCENT

    # -----------------------------------
    # Core Logic
    # -----------------------------------

    if normalized_signal == "BUY":
        entry = latest["high"] + buffer_amount

        raw_sl = min(
            recent_candles["low"].min(),
            latest_kijun,
        )

        max_allowed_sl = entry * (1 - MAX_RISK_PCT)
        stop_loss = max(raw_sl, max_allowed_sl)

        risk = entry - stop_loss

        if risk <= 0:
            raise TradeLevelsError(
                "Invalid BUY setup: calculated risk is not positive."
            )

        target_1 = entry + (2 * risk)
        target_2 = entry + (3 * risk)

    else:
        entry = latest["low"] - buffer_amount

        raw_sl = max(
            recent_candles["high"].max(),
            latest_kijun,
        )

        max_allowed_sl = entry * (1 + MAX_RISK_PCT)
        stop_loss = min(raw_sl, max_allowed_sl)

        risk = stop_loss - entry

        if risk <= 0:
            raise TradeLevelsError(
                "Invalid SELL setup: calculated risk is not positive."
            )

        target_1 = entry - (2 * risk)
        target_2 = entry - (3 * risk)

    # -----------------------------------
    # Return
    # -----------------------------------

    return {
        "entry": _round_level(entry),
        "sl": _round_level(stop_loss),
        "t1": _round_level(target_1),
        "t2": _round_level(target_2),
        "risk": _round_level(risk),
        "rr_1": 2,
        "rr_2": 3,
    }
