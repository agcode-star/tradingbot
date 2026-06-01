import pandas as pd


BASE_COLUMNS = ["date", "open", "high", "low", "close", "volume"]


class IndicatorError(Exception):
    """Raised when indicator calculation cannot be completed safely."""


def _validate_input_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or not isinstance(df, pd.DataFrame):
        raise IndicatorError("Input must be a pandas DataFrame.")

    missing_columns = [
        column for column in BASE_COLUMNS
        if column not in df.columns
    ]

    if missing_columns:
        raise IndicatorError(
            f"Missing required columns: {', '.join(missing_columns)}"
        )

    validated = df.copy()

    validated["date"] = pd.to_datetime(
        validated["date"],
        errors="coerce"
    )

    validated = validated.dropna(subset=["date"])

    validated = (
        validated
        .sort_values("date")
        .reset_index(drop=True)
    )

    numeric_columns = [
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]

    for column in numeric_columns:
        validated[column] = pd.to_numeric(
            validated[column],
            errors="coerce"
        )

    validated = validated.dropna(
        subset=["open", "high", "low", "close", "volume"]
    )

    return validated


def calculate_rsi(
    df: pd.DataFrame,
    period: int = 14
) -> pd.DataFrame:
    """
    Add RSI using Wilder-style smoothing.
    """

    if period <= 0:
        raise IndicatorError(
            "RSI period must be greater than 0."
        )

    result = _validate_input_dataframe(df)

    close_delta = result["close"].diff()

    gain = close_delta.clip(lower=0)
    loss = -close_delta.clip(upper=0)

    average_gain = gain.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    average_loss = loss.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    relative_strength = average_gain.div(
        average_loss.replace(0, pd.NA)
    )

    rsi = 100 - (100 / (1 + relative_strength))

    result["rsi"] = (
        rsi.fillna(100)
        .where(average_loss.ne(0), 100)
    )

    result.loc[
        average_gain.eq(0) & average_loss.eq(0),
        "rsi"
    ] = pd.NA

    return result


def calculate_ema(
    df: pd.DataFrame,
    period: int = 20
) -> pd.DataFrame:
    """
    Add EMA column using close price.
    """

    if period <= 0:
        raise IndicatorError(
            "EMA period must be greater than 0."
        )

    result = _validate_input_dataframe(df)

    result["ema"] = result["close"].ewm(
        span=period,
        adjust=False,
        min_periods=period
    ).mean()

    return result


def calculate_volume_breakout(
    df: pd.DataFrame,
    multiplier: float = 1.5,
    window: int = 20,
) -> pd.DataFrame:
    """
    Add volume breakout flag.

    True if:
    Current volume > rolling average volume × multiplier
    """

    if multiplier <= 0:
        raise IndicatorError(
            "Volume breakout multiplier must be greater than 0."
        )

    if window <= 0:
        raise IndicatorError(
            "Rolling window must be greater than 0."
        )

    result = _validate_input_dataframe(df)

    average_volume = result["volume"].rolling(
        window=window,
        min_periods=window
    ).mean()

    result["avg_volume"] = average_volume

    result["volume_breakout"] = (
        result["volume"] > (average_volume * multiplier)
    )

    result["volume_breakout"] = (
        result["volume_breakout"]
        .fillna(False)
    )

    return result


def calculate_ichimoku(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add Ichimoku Cloud columns for trading scanner logic.

    IMPORTANT:
    Senkou A / B are NOT forward shifted
    because scanner needs current cloud comparison.

    Chikou is converted into comparison logic:
    current close vs close 26 candles ago
    """

    result = _validate_input_dataframe(df)

    # -------------------------
    # Tenkan-sen (9 period)
    # -------------------------

    nine_period_high = result["high"].rolling(
        window=9,
        min_periods=9
    ).max()

    nine_period_low = result["low"].rolling(
        window=9,
        min_periods=9
    ).min()

    result["tenkan_sen"] = (
        nine_period_high + nine_period_low
    ) / 2

    # -------------------------
    # Kijun-sen (26 period)
    # -------------------------

    twenty_six_period_high = result["high"].rolling(
        window=26,
        min_periods=26
    ).max()

    twenty_six_period_low = result["low"].rolling(
        window=26,
        min_periods=26
    ).min()

    result["kijun_sen"] = (
        twenty_six_period_high + twenty_six_period_low
    ) / 2

    # -------------------------
    # Senkou Span A
    # (NO forward shift)
    # Scanner compares current price against
    # current cloud boundary, not a lagged one.
    # -------------------------

    result["senkou_span_a"] = (
        result["tenkan_sen"] +
        result["kijun_sen"]
    ) / 2

    # -------------------------
    # Senkou Span B (52 period)
    # (NO forward shift)
    # -------------------------

    fifty_two_period_high = result["high"].rolling(
        window=52,
        min_periods=52
    ).max()

    fifty_two_period_low = result["low"].rolling(
        window=52,
        min_periods=52
    ).min()

    result["senkou_span_b"] = (
        fifty_two_period_high +
        fifty_two_period_low
    ) / 2

    # -------------------------
    # Chikou Logic
    # (Better for scanner)
    # -------------------------

    result["chikou_reference"] = result["close"].shift(26)

    result["chikou_bullish"] = (
        result["close"] >
        result["chikou_reference"]
    )

    result["chikou_bearish"] = (
        result["close"] <
        result["chikou_reference"]
    )

    return result


def apply_all_indicators(
    df: pd.DataFrame
) -> pd.DataFrame:
    """
    Apply all indicators and return
    strategy-ready DataFrame.
    """

    result = _validate_input_dataframe(df)

    result = calculate_rsi(result)
    result = calculate_ema(result)
    result = calculate_volume_breakout(result)
    result = calculate_ichimoku(result)

    return result.reset_index(drop=True)
