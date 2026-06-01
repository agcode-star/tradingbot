from typing import Any

import pandas as pd
from strategy_config import *


REQUIRED_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "rsi",
    "ema",
    "volume_breakout",
    "tenkan_sen",
    "kijun_sen",
    "senkou_span_a",
    "senkou_span_b",
    "chikou_bullish",
    "chikou_bearish",
]


class StrategyError(Exception):
    """Raised when signal evaluation cannot be completed safely."""


def _validate_indicator_dataframe(
    df: pd.DataFrame,
    name: str
) -> pd.DataFrame:
    if df is None or not isinstance(df, pd.DataFrame):
        raise StrategyError(f"{name} must be a pandas DataFrame.")

    missing_columns = [
        column for column in REQUIRED_COLUMNS
        if column not in df.columns
    ]

    if missing_columns:
        raise StrategyError(
            f"{name} is missing required columns: "
            f"{', '.join(missing_columns)}"
        )

    validated = df.copy()

    validated["date"] = pd.to_datetime(
        validated["date"],
        errors="coerce"
    )

    validated = (
        validated
        .dropna(subset=["date"])
        .sort_values("date")
        .reset_index(drop=True)
    )

    return validated


def _get_latest_row(
    df: pd.DataFrame,
    name: str
) -> pd.Series:
    if df.empty:
        raise StrategyError(f"{name} is empty.")

    return df.iloc[-1]


def _get_previous_row(
    df: pd.DataFrame,
    name: str
) -> pd.Series:
    if len(df) < 2:
        raise StrategyError(
            f"{name} needs at least 2 rows "
            f"to evaluate RSI trend."
        )

    return df.iloc[-2]


def _is_missing(value: Any) -> bool:
    return pd.isna(value)


def _bool_value(value: Any) -> bool:
    if _is_missing(value):
        return False

    return bool(value)


# -----------------------------------
# DAILY CONTEXT
# -----------------------------------

def _daily_buy_context(
    row: pd.Series
) -> dict[str, bool]:
    return {
        "rsi_band": (
            30 <= row["rsi"] <= 48
            if not _is_missing(row["rsi"])
            else False
        ),

        "close_above_ema": (
            row["close"] > row["ema"]
            if not (
                _is_missing(row["close"])
                or _is_missing(row["ema"])
            )
            else False
        ),

        "volume_breakout": _bool_value(
            row["volume_breakout"]
        ),
    }


def _daily_sell_context(
    row: pd.Series
) -> dict[str, bool]:
    return {
        "rsi_band": (
            52 <= row["rsi"] <= 70
            if not _is_missing(row["rsi"])
            else False
        ),

        "close_below_ema": (
            row["close"] < row["ema"]
            if not (
                _is_missing(row["close"])
                or _is_missing(row["ema"])
            )
            else False
        ),

        "volume_breakout": _bool_value(
            row["volume_breakout"]
        ),
    }


def _daily_buy_strength(
    checks: dict[str, bool]
) -> bool:
    """
    Stronger daily BUY filter:
    RSI band
    +
    (Close > EMA OR Volume Breakout)
    """

    return (
        checks["rsi_band"]
        and (
            checks["close_above_ema"]
            or checks["volume_breakout"]
        )
    )


def _daily_sell_strength(
    checks: dict[str, bool]
) -> bool:
    """
    Stronger daily SELL filter:
    RSI band
    +
    (Close < EMA OR Volume Breakout)
    """

    return (
        checks["rsi_band"]
        and (
            checks["close_below_ema"]
            or checks["volume_breakout"]
        )
    )


# -----------------------------------
# INTRADAY CONTEXT
# -----------------------------------

# -----------------------------------
# INTRADAY CONTEXT
# VERSION 2 (CHIKOU OPTIONAL)
# -----------------------------------

def _intraday_buy_context(
    current_row: pd.Series,
    previous_row: pd.Series
) -> dict[str, bool]:
    """
    BUY Entry Logic (Version 2)

    Mandatory:
    - Close > Senkou Span A
    - Close > Senkou Span B
    - Tenkan > Kijun
    - RSI > 40
    - RSI Rising

    Optional:
    - Chikou Bullish

    Why:
    Chikou should be confirmation only,
    not a hard blocker for BUY.
    """

    return {
        "close_above_span_a": (
            current_row["close"] >
            current_row["senkou_span_a"]
            if not (
                _is_missing(current_row["close"])
                or _is_missing(current_row["senkou_span_a"])
            )
            else False
        ),

        "close_above_span_b": (
            current_row["close"] >
            current_row["senkou_span_b"]
            if not (
                _is_missing(current_row["close"])
                or _is_missing(current_row["senkou_span_b"])
            )
            else False
        ),

        "tenkan_above_kijun": (
            current_row["tenkan_sen"] >
            current_row["kijun_sen"]
            if not (
                _is_missing(current_row["tenkan_sen"])
                or _is_missing(current_row["kijun_sen"])
            )
            else False
        ),

        "rsi_above_40": (
            current_row["rsi"] > 40
            if not _is_missing(current_row["rsi"])
            else False
        ),

        "rsi_rising": (
            current_row["rsi"] >
            previous_row["rsi"]
            if not (
                _is_missing(current_row["rsi"])
                or _is_missing(previous_row["rsi"])
            )
            else False
        ),

        # Optional confirmation only
        "chikou_bullish": _bool_value(
            current_row["chikou_bullish"]
        ),
    }


def _intraday_sell_context(
    current_row: pd.Series,
    previous_row: pd.Series
) -> dict[str, bool]:
    """
    SELL Entry Logic (Version 2)

    Mandatory:
    - Close < Senkou Span A
    - Close < Senkou Span B
    - Tenkan < Kijun
    - RSI < 60
    - RSI Falling

    Optional:
    - Chikou Bearish

    Why:
    Chikou should be confirmation only,
    not a hard blocker for SELL.
    """

    return {
        "close_below_span_a": (
            current_row["close"] <
            current_row["senkou_span_a"]
            if not (
                _is_missing(current_row["close"])
                or _is_missing(current_row["senkou_span_a"])
            )
            else False
        ),

        "close_below_span_b": (
            current_row["close"] <
            current_row["senkou_span_b"]
            if not (
                _is_missing(current_row["close"])
                or _is_missing(current_row["senkou_span_b"])
            )
            else False
        ),

        "tenkan_below_kijun": (
            current_row["tenkan_sen"] <
            current_row["kijun_sen"]
            if not (
                _is_missing(current_row["tenkan_sen"])
                or _is_missing(current_row["kijun_sen"])
            )
            else False
        ),

        "rsi_below_60": (
            current_row["rsi"] < 60
            if not _is_missing(current_row["rsi"])
            else False
        ),

        "rsi_falling": (
            current_row["rsi"] <
            previous_row["rsi"]
            if not (
                _is_missing(current_row["rsi"])
                or _is_missing(previous_row["rsi"])
            )
            else False
        ),

        # Optional confirmation only
        "chikou_bearish": _bool_value(
            current_row["chikou_bearish"]
        ),
    }


# -----------------------------------
# HELPERS
# -----------------------------------
def _all_true_except_chikou(
    checks: dict[str, bool]
) -> bool:
    """
    Chikou is excluded from hard validation.

    Used for:
    BUY / SELL final signal generation
    """

    filtered_checks = {
        key: value
        for key, value in checks.items()
        if "chikou" not in key
    }

    return all(filtered_checks.values())

def _count_true(
    checks: dict[str, bool]
) -> int:
    return sum(
        1 for value in checks.values()
        if value
    )


def _build_reason(
    direction: str,
    daily_checks: dict[str, bool],
    intraday_checks: dict[str, bool],
) -> str:
    combined = {
        **daily_checks,
        **intraday_checks
    }

    passed = [
        name for name, value in combined.items()
        if value
    ]

    failed = [
        name for name, value in combined.items()
        if not value
    ]

    if direction == "WAIT":
        if failed:
            return (
                "Conditions not met: "
                + ", ".join(failed)
            )

        return "No valid setup."

    reason_parts = []

    if passed:
        reason_parts.append(
            "Matched: " + ", ".join(passed)
        )

    if failed:
        reason_parts.append(
            "Missing: " + ", ".join(failed)
        )

    return ". ".join(reason_parts)


def _grade_setup(
    daily_checks: dict[str, bool],
    intraday_checks: dict[str, bool],
    direction: str,
) -> str:
    daily_core = daily_checks.get(
        "rsi_band",
        False
    )

    intraday_score = _count_true(
        intraday_checks
    )

    daily_bonus_score = _count_true(
        {
            key: value
            for key, value in daily_checks.items()
            if key != "rsi_band"
        }
    )

    if direction in {"BUY", "SELL"}:
        if (
            daily_core
            and intraday_score == len(intraday_checks)
            and daily_bonus_score >= 1
        ):
            return "A"

        if (
            daily_core
            and intraday_score >= 4
        ):
            return "B"

        return "AVOID"

    if (
        daily_core
        and intraday_score >= 4
    ):
        return "B"

    return "AVOID"


# -----------------------------------
# MAIN SIGNAL FUNCTIONS
# -----------------------------------

def evaluate_buy_signal(
    df_daily: pd.DataFrame,
    df_75min: pd.DataFrame
) -> str:
    daily = _validate_indicator_dataframe(
        df_daily,
        "df_daily"
    )

    intraday = _validate_indicator_dataframe(
        df_75min,
        "df_75min"
    )

    daily_row = _get_latest_row(
        daily,
        "df_daily"
    )

    intraday_row = _get_latest_row(
        intraday,
        "df_75min"
    )

    intraday_previous_row = _get_previous_row(
        intraday,
        "df_75min"
    )

    daily_checks = _daily_buy_context(
        daily_row
    )

    intraday_checks = _intraday_buy_context(
        intraday_row,
        intraday_previous_row
    )

    daily_strength = _daily_buy_strength(
        daily_checks
    )

    if (
        daily_strength
        and _all_true_except_chikou(intraday_checks)
    ):
        return "BUY"

    return "WAIT"


def evaluate_sell_signal(
    df_daily: pd.DataFrame,
    df_75min: pd.DataFrame
) -> str:
    daily = _validate_indicator_dataframe(
        df_daily,
        "df_daily"
    )

    intraday = _validate_indicator_dataframe(
        df_75min,
        "df_75min"
    )

    daily_row = _get_latest_row(
        daily,
        "df_daily"
    )

    intraday_row = _get_latest_row(
        intraday,
        "df_75min"
    )

    intraday_previous_row = _get_previous_row(
        intraday,
        "df_75min"
    )

    daily_checks = _daily_sell_context(
        daily_row
    )

    intraday_checks = _intraday_sell_context(
        intraday_row,
        intraday_previous_row
    )

    daily_strength = _daily_sell_strength(
        daily_checks
    )

    if (
        daily_strength
        and _all_true_except_chikou(intraday_checks)
    ):
        return "SELL"

    return "WAIT"

# -----------------------------------
# VERSION 3 — SCORE-BASED STRATEGY ENGINE
# Replace generate_trade_signal()
# inside strategy.py with this version
# -----------------------------------

def generate_trade_signal(
    df_daily: pd.DataFrame,
    df_75min: pd.DataFrame
) -> dict[str, str]:
    """
    Version 3:
    Score-based signal engine

    BUY / SELL is decided using weighted scoring
    instead of strict hard-fail logic.

    This is much better for real F&O scanning.
    """

    daily = _validate_indicator_dataframe(
        df_daily,
        "df_daily"
    )

    intraday = _validate_indicator_dataframe(
        df_75min,
        "df_75min"
    )

    daily_row = _get_latest_row(
        daily,
        "df_daily"
    )

    intraday_row = _get_latest_row(
        intraday,
        "df_75min"
    )

    intraday_previous_row = _get_previous_row(
        intraday,
        "df_75min"
    )

    # -----------------------------------
    # BUY SIDE CHECKS
    # -----------------------------------

    buy_score = 0.0
    buy_reasons = []

    # Daily RSI Bias
    if not _is_missing(daily_row["rsi"]) and daily_row["rsi"] < RSI_BUY_BIAS_LEVEL:
        buy_score += 1
        buy_reasons.append(f"Daily RSI < {RSI_BUY_BIAS_LEVEL}")

    # Daily Trend
    if not (
        _is_missing(daily_row["close"])
        or _is_missing(daily_row["ema"])
    ) and daily_row["close"] > daily_row["ema"]:
        buy_score += 1
        buy_reasons.append("Close > EMA")

    # Price above cloud
    if (
        intraday_row["close"] > intraday_row["senkou_span_a"]
        and intraday_row["close"] > intraday_row["senkou_span_b"]
    ):
        buy_score += 1
        buy_reasons.append("Price above cloud")

    # Tenkan > Kijun
    if (
        intraday_row["tenkan_sen"] >
        intraday_row["kijun_sen"]
    ):
        buy_score += 1
        buy_reasons.append("Tenkan > Kijun")

    # RSI Rising
    if (
        intraday_row["rsi"] >
        intraday_previous_row["rsi"]
    ):
        buy_score += 1
        buy_reasons.append("RSI Rising")

    # Chikou confirmation (optional)
    if _bool_value(intraday_row["chikou_bullish"]):
        buy_score += CHIKOU_WEIGHT
        buy_reasons.append("Chikou Bullish")

    # Volume breakout (optional)
    if _bool_value(daily_row["volume_breakout"]):
        buy_score += VOLUME_BREAKOUT_WEIGHT
        buy_reasons.append("Volume Breakout")

    # -----------------------------------
    # SELL SIDE CHECKS
    # -----------------------------------

    sell_score = 0.0
    sell_reasons = []

    # Daily RSI Bias
    if not _is_missing(daily_row["rsi"]) and daily_row["rsi"] > RSI_SELL_BIAS_LEVEL:
        sell_score += 1
        sell_reasons.append(f"Daily RSI > {RSI_SELL_BIAS_LEVEL}")

    # Daily Trend
    if not (
        _is_missing(daily_row["close"])
        or _is_missing(daily_row["ema"])
    ) and daily_row["close"] < daily_row["ema"]:
        sell_score += 1
        sell_reasons.append("Close < EMA")

    # Price below cloud
    if (
        intraday_row["close"] < intraday_row["senkou_span_a"]
        and intraday_row["close"] < intraday_row["senkou_span_b"]
    ):
        sell_score += 1
        sell_reasons.append("Price below cloud")

    # Tenkan < Kijun
    if (
        intraday_row["tenkan_sen"] <
        intraday_row["kijun_sen"]
    ):
        sell_score += 1
        sell_reasons.append("Tenkan < Kijun")

    # RSI Falling
    if (
        intraday_row["rsi"] <
        intraday_previous_row["rsi"]
    ):
        sell_score += 1
        sell_reasons.append("RSI Falling")

    # Chikou confirmation (optional)
    if _bool_value(intraday_row["chikou_bearish"]):
        sell_score += CHIKOU_WEIGHT
        sell_reasons.append("Chikou Bearish")

    # Volume breakout (optional)
    if _bool_value(daily_row["volume_breakout"]):
        sell_score += VOLUME_BREAKOUT_WEIGHT
        sell_reasons.append("Volume Breakout")

    # -----------------------------------
    # FINAL DECISION LOGIC
    # -----------------------------------

    # BUY Decision
    if buy_score >= A_GRADE_THRESHOLD and buy_score > sell_score:
        return {
            "signal": "BUY",
            "setup_grade": "A",
            "reason": f"BUY Score: {buy_score} | "
                      + ", ".join(buy_reasons)
        }

    if buy_score >= B_GRADE_THRESHOLD and buy_score > sell_score:
        return {
            "signal": "WAIT",
            "setup_grade": "B",
            "reason": f"Near BUY Setup | Score: {buy_score} | "
                      + ", ".join(buy_reasons)
        }

    # SELL Decision
    if sell_score >= A_GRADE_THRESHOLD and sell_score > buy_score:
        return {
            "signal": "SELL",
            "setup_grade": "A",
            "reason": f"SELL Score: {sell_score} | "
                      + ", ".join(sell_reasons)
        }

    if sell_score >= B_GRADE_THRESHOLD and sell_score > buy_score:
        return {
            "signal": "WAIT",
            "setup_grade": "B",
            "reason": f"Near SELL Setup | Score: {sell_score} | "
                      + ", ".join(sell_reasons)
        }

    # Default WAIT
    return {
        "signal": "WAIT",
        "setup_grade": "AVOID",
        "reason": (
            f"No strong setup | "
            f"BUY Score: {buy_score} | "
            f"SELL Score: {sell_score}"
        )
    }



'''def generate_trade_signal(
    df_daily: pd.DataFrame,
    df_75min: pd.DataFrame
) -> dict[str, str]:
    daily = _validate_indicator_dataframe(
        df_daily,
        "df_daily"
    )

    intraday = _validate_indicator_dataframe(
        df_75min,
        "df_75min"
    )

    daily_row = _get_latest_row(
        daily,
        "df_daily"
    )

    intraday_row = _get_latest_row(
        intraday,
        "df_75min"
    )

    intraday_previous_row = _get_previous_row(
        intraday,
        "df_75min"
    )

    buy_daily_checks = _daily_buy_context(
        daily_row
    )

    buy_intraday_checks = _intraday_buy_context(
        intraday_row,
        intraday_previous_row
    )

    sell_daily_checks = _daily_sell_context(
        daily_row
    )

    sell_intraday_checks = _intraday_sell_context(
        intraday_row,
        intraday_previous_row
    )

    buy_signal = (
        "BUY"
        if (
            _daily_buy_strength(
                buy_daily_checks
            )
            and _all_true_except_chikou(
                buy_intraday_checks
            )
        )
        else "WAIT"
    )

    sell_signal = (
        "SELL"
        if (
            _daily_sell_strength(
                sell_daily_checks
            )
            and _all_true_except_chikou(
                sell_intraday_checks
            )
        )
        else "WAIT"
    )

    if (
        buy_signal == "BUY"
        and sell_signal == "SELL"
    ):
        return {
            "signal": "WAIT",
            "setup_grade": "AVOID",
            "reason": (
                "Conflicting buy and sell "
                "conditions detected."
            ),
        }

    if buy_signal == "BUY":
        return {
            "signal": "BUY",
            "setup_grade": _grade_setup(
                buy_daily_checks,
                buy_intraday_checks,
                "BUY"
            ),
            "reason": _build_reason(
                "BUY",
                buy_daily_checks,
                buy_intraday_checks
            ),
        }

    if sell_signal == "SELL":
        return {
            "signal": "SELL",
            "setup_grade": _grade_setup(
                sell_daily_checks,
                sell_intraday_checks,
                "SELL"
            ),
            "reason": _build_reason(
                "SELL",
                sell_daily_checks,
                sell_intraday_checks
            ),
        }

    buy_candidate_score = (
        _count_true(buy_intraday_checks)
        + _count_true(buy_daily_checks)
    )

    sell_candidate_score = (
        _count_true(sell_intraday_checks)
        + _count_true(sell_daily_checks)
    )

    if buy_candidate_score >= sell_candidate_score:
        return {
            "signal": "WAIT",
            "setup_grade": _grade_setup(
                buy_daily_checks,
                buy_intraday_checks,
                "WAIT"
            ),
            "reason": _build_reason(
                "WAIT",
                buy_daily_checks,
                buy_intraday_checks
            ),
        }

    return {
        "signal": "WAIT",
        "setup_grade": _grade_setup(
            sell_daily_checks,
            sell_intraday_checks,
            "WAIT"
        ),
        "reason": _build_reason(
            "WAIT",
            sell_daily_checks,
            sell_intraday_checks
        ),
    }
    '''
