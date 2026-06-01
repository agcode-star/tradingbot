import re
from pathlib import Path
from typing import Any

from strategy_config import (
    TOP_BUY_ALERT_COUNT,
    TOP_SELL_ALERT_COUNT,
    SIGNAL_HISTORY_RETENTION_DAYS,
)

import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
SIGNAL_HISTORY_PATH = BASE_DIR / "signal_history.csv"

HISTORY_COLUMNS = [
    "date",
    "symbol",
    "signal",
    "setup_grade",
    "buy_score",
    "sell_score",
    "reason",
]

'''TREND_PRIORITY = {
    "Strengthening Bullish Setup": 0,
    "Strengthening Bearish Setup": 1,
    "Stable Setup": 2,
    "Weakening Bullish Setup": 3,
    "Weakening Bearish Setup": 4,
    "Insufficient history": 5,
}'''


class SignalTrackerError(Exception):
    """Raised when signal history tracking cannot be completed safely."""


def _ensure_history_file() -> None:
    """
    Create signal_history.csv if it does not exist.
    """
    if SIGNAL_HISTORY_PATH.exists():
        return

    pd.DataFrame(columns=HISTORY_COLUMNS).to_csv(
        SIGNAL_HISTORY_PATH,
        index=False
    )


def _read_history() -> pd.DataFrame:
    """
    Safely read signal history.
    """
    _ensure_history_file()

    history = pd.read_csv(SIGNAL_HISTORY_PATH)

    for column in HISTORY_COLUMNS:
        if column not in history.columns:
            history[column] = pd.NA

    history = history[HISTORY_COLUMNS].copy()

    history["date"] = pd.to_datetime(
        history["date"],
        errors="coerce"
    )

    history["symbol"] = history["symbol"].astype("string")
    history["signal"] = history["signal"].astype("string")
    history["setup_grade"] = history["setup_grade"].astype("string")
    history["reason"] = history["reason"].astype("string")

    history["buy_score"] = pd.to_numeric(
        history["buy_score"],
        errors="coerce"
    )

    history["sell_score"] = pd.to_numeric(
        history["sell_score"],
        errors="coerce"
    )

    return history


def _write_history(history: pd.DataFrame) -> None:
    """
    Safely write signal history.
    """
    output = history.copy()

    output["date"] = pd.to_datetime(
        output["date"],
        errors="coerce"
    ).dt.strftime("%Y-%m-%d")

    output.to_csv(
        SIGNAL_HISTORY_PATH,
        index=False
    )

def _extract_score(
    reason: str,
    label: str
) -> float | None:
    """
    Extract BUY / SELL score from reason string.

    Supports:

    BUY:
    BUY Score: 4.5

    SELL:
    SELL Score: 4.5

    WAIT:
    Near BUY Setup | Score: 3.5
    Near SELL Setup | Score: 3.5
    """

    if not reason:
        return None

    reason = str(reason).strip()

    # -----------------------------------
    # Direct BUY / SELL score
    # Example:
    # BUY Score: 4.5
    # SELL Score: 4.5
    # -----------------------------------

    direct_pattern = (
        rf"{label}\s*Score:\s*"
        r"([0-9]+(?:\.[0-9]+)?)"
    )

    direct_match = re.search(
        direct_pattern,
        reason,
        flags=re.IGNORECASE
    )

    if direct_match:
        try:
            return float(
                direct_match.group(1)
            )
        except ValueError:
            pass

    # -----------------------------------
    # Near Setup score
    # Example:
    # Near BUY Setup | Score: 3.5
    # Near SELL Setup | Score: 3.5
    # -----------------------------------

    if f"Near {label} Setup".lower() in reason.lower():

        fallback_pattern = (
            r"Score:\s*"
            r"([0-9]+(?:\.[0-9]+)?)"
        )

        fallback_match = re.search(
            fallback_pattern,
            reason,
            flags=re.IGNORECASE
        )

        if fallback_match:
            try:
                return float(
                    fallback_match.group(1)
                )
            except ValueError:
                pass

    return None

def _normalize_scan_results(
    scan_results: dict[str, Any]
) -> pd.DataFrame:
    """
    Normalize scanner output into
    signal history rows.
    """

    if not isinstance(scan_results, dict):
        raise SignalTrackerError(
            "scan_results must be a dictionary."
        )

    records = []

    sections = [
        "buy_candidates",
        "sell_candidates",
        "wait_candidates",
    ]

    for section in sections:
        candidates = scan_results.get(section, [])

        if not isinstance(candidates, list):
            continue

        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue

            reason = str(
                candidate.get("reason", "")
            )

            record = {
                "date": pd.Timestamp.now().normalize(),
                "symbol": str(
                    candidate.get("symbol", "")
                ).strip().upper(),

                "signal": str(
                    candidate.get("signal", "WAIT")
                ).strip().upper(),

                "setup_grade": str(
                    candidate.get("setup_grade", "AVOID")
                ).strip().upper(),

                "buy_score": candidate.get("buy_score"),
                "sell_score": candidate.get("sell_score"),
                "reason": reason,
            }

            if not record["symbol"]:
                continue

            if record["buy_score"] is None:
                record["buy_score"] = _extract_score(
                    reason,
                    "BUY"
                )

            if record["sell_score"] is None:
                record["sell_score"] = _extract_score(
                    reason,
                    "SELL"
                )

            records.append(record)

    if not records:
        return pd.DataFrame(
            columns=HISTORY_COLUMNS
        )

    df = pd.DataFrame.from_records(records)

    df["date"] = pd.to_datetime(
        df["date"],
        errors="coerce"
    ).dt.normalize()

    df["buy_score"] = pd.to_numeric(
        df["buy_score"],
        errors="coerce"
    )

    df["sell_score"] = pd.to_numeric(
        df["sell_score"],
        errors="coerce"
    )

    df = df.dropna(
        subset=["date"]
    )

    df = df.drop_duplicates(
        subset=["date", "symbol"],
        keep="last"
    )

    return df[HISTORY_COLUMNS]


def save_scan_results(
    scan_results: dict[str, Any]
) -> None:
    """
    Save scanner results into CSV.

    Prevent duplicate same-day entries.
    """

    new_rows = _normalize_scan_results(
        scan_results
    )

    if new_rows.empty:
        return

    history = _read_history()

    combined = pd.concat(
        [history, new_rows],
        ignore_index=True
    )

    combined["date"] = pd.to_datetime(
        combined["date"],
        errors="coerce"
    ).dt.normalize()

    combined["symbol"] = (
        combined["symbol"]
        .astype("string")
        .str.upper()
        .str.strip()
    )

    combined = combined.dropna(
        subset=["date", "symbol"]
    )

    combined = combined.drop_duplicates(
        subset=["date", "symbol"],
        keep="last"
    )
   
# -----------------------------------
# Keep only recent history
# -----------------------------------

    cutoff_date = (
    pd.Timestamp.now().normalize()
    - pd.Timedelta(
        days=SIGNAL_HISTORY_RETENTION_DAYS
    )
)

    combined = combined[
    combined["date"] >= cutoff_date
]

    combined = combined.sort_values(
        ["date", "symbol"]
    ).reset_index(drop=True)

    _write_history(combined)


def save_single_signal(record: dict) -> None:
    """
    Save one stock's signal to history immediately.
    Ensures today's signal is present before get_signal_trend reads history.
    """
    symbol = str(record.get("symbol", "")).strip().upper()
    if not symbol:
        return

    reason = str(record.get("reason", ""))

    buy_score = record.get("buy_score")
    sell_score = record.get("sell_score")

    if buy_score is None:
        buy_score = _extract_score(reason, "BUY")
    if sell_score is None:
        sell_score = _extract_score(reason, "SELL")

    new_row = pd.DataFrame([{
        "date": pd.Timestamp.now().normalize(),
        "symbol": symbol,
        "signal": str(record.get("signal", "WAIT")).strip().upper(),
        "setup_grade": str(record.get("setup_grade", "AVOID")).strip().upper(),
        "buy_score": pd.to_numeric(buy_score, errors="coerce"),
        "sell_score": pd.to_numeric(sell_score, errors="coerce"),
        "reason": reason,
    }])

    history = _read_history()

    combined = pd.concat([history, new_row], ignore_index=True)

    combined["date"] = pd.to_datetime(
        combined["date"], errors="coerce"
    ).dt.normalize()

    combined["symbol"] = (
        combined["symbol"].astype("string").str.upper().str.strip()
    )

    combined = combined.dropna(subset=["date", "symbol"])
    combined = combined.drop_duplicates(subset=["date", "symbol"], keep="last")
    combined = combined.sort_values(["date", "symbol"]).reset_index(drop=True)

    _write_history(combined)


def get_recent_signal_history(
    symbol: str,
    days: int = 3
) -> pd.DataFrame:
    """
    Return last N records for one symbol.
    """

    if days <= 0:
        raise SignalTrackerError(
            "days must be greater than 0."
        )

    normalized_symbol = (
        symbol.strip().upper()
    )

    if not normalized_symbol:
        raise SignalTrackerError(
            "symbol cannot be empty."
        )

    history = _read_history()

    filtered = history[
        history["symbol"].str.upper()
        == normalized_symbol
    ].copy()

    filtered = filtered.sort_values(
        "date"
    ).tail(days).reset_index(drop=True)

    return filtered


def _classify_score_trend(
    scores: list[float],
    bullish: bool
) -> str:
    """
    Improved trend classification using:

    1. Overall 3-day movement
    2. Recent momentum (last 2 candles)

    This avoids:
    - overreaction from only last 2 candles
    - underreaction from only first vs latest

    Better suited for practical trading decisions.
    """

    if len(scores) < 3:
        return "Insufficient history"

    first = scores[-3]
    previous = scores[-2]
    latest = scores[-1]

    if pd.isna(first) or pd.isna(previous) or pd.isna(latest):
        return "Insufficient history"

    overall_change = latest - first
    recent_change = latest - previous

    # Score movement usually happens in 0.5 steps
    threshold = 0.5

    # -----------------------------------
    # Bullish Trend Logic
    # -----------------------------------

    if bullish:
        if overall_change >= threshold and recent_change >= 0:
            return "Strengthening Bullish Setup"

        if overall_change <= -threshold and recent_change <= 0:
            return "Weakening Bullish Setup"

        return "Stable Setup"

    # -----------------------------------
    # Bearish Trend Logic
    # -----------------------------------

    else:
        if overall_change >= threshold and recent_change >= 0:
            return "Strengthening Bearish Setup"

        if overall_change <= -threshold and recent_change <= 0:
            return "Weakening Bearish Setup"

        return "Stable Setup"


def get_signal_trend(
    symbol: str
) -> str:
    """
    Determine latest signal trend
    for a symbol using last 3 days.
    """

    history = get_recent_signal_history(
        symbol,
        days=3
    )

    if len(history) < 3:
        return "Insufficient history"

    signal_sequence = (
        history["signal"]
        .astype(str)
        .str.strip()
        .str.upper()
        .tolist()
    )

    if len(signal_sequence) >= 3:
        recent_signals = signal_sequence[-3:]

         
         # ===================================
         # V2.2 — Major Reversal Patterns
         # Highest Priority
         # ===================================

         # SELL → SELL → BUY
        if recent_signals == ["SELL", "SELL", "BUY"]:
            return "Major Bullish Reversal"

        # BUY → BUY → SELL
        if recent_signals == ["BUY", "BUY", "SELL"]:
            return "Major Bearish Reversal"

        # ===================================
        # V2.2 — Failed Breakout Patterns
        # Very Strong Trap Signals
        # ===================================

        # WAIT → SELL → BUY
        if recent_signals == ["WAIT", "SELL", "BUY"]:
            return "Failed Bearish Breakdown"

        #  WAIT → BUY → SELL
        if recent_signals == ["WAIT", "BUY", "SELL"]:
            return "Failed Bullish Breakout"

        # ===================================
        # V2.1 — Reversal Patterns
        # ===================================

        if recent_signals == ["SELL", "WAIT", "BUY"]:
            return "Bullish Reversal Setup"

        if recent_signals == ["BUY", "WAIT", "SELL"]:
            return "Bearish Reversal Setup"

        if recent_signals == ["SELL", "SELL", "WAIT"]:
            return "Weakening Bearish Setup"

        if recent_signals == ["BUY", "BUY", "WAIT"]:
            return "Weakening Bullish Setup"
        # --------- # Fresh Breakout Patterns 
        # # ----------------------------------- 
        if recent_signals == ["WAIT", "WAIT", "BUY"]: 
            return "Fresh Bullish Breakout" 
        if recent_signals == ["WAIT", "WAIT", "SELL"]: 
            return "Fresh Bearish Breakdown"

    latest_signal = str(
        history.iloc[-1]["signal"]
    ).upper()

    # -----------------------------------
    # Clean score lists
    # Remove NaN values before analysis
    # -----------------------------------

    buy_scores = (
        history["buy_score"]
        .dropna()
        .astype(float)
        .tolist()
    )

    sell_scores = (
        history["sell_score"]
        .dropna()
        .astype(float)
        .tolist()
    )

    # -----------------------------------
    # BUY Signal
    # -----------------------------------

    if latest_signal == "BUY":
        if len(buy_scores) < 3:
            return "Insufficient history"

        return _classify_score_trend(
            buy_scores,
            bullish=True
        )

    # -----------------------------------
    # SELL Signal
    # -----------------------------------

    if latest_signal == "SELL":
        if len(sell_scores) < 3:
            return "Insufficient history"

        return _classify_score_trend(
            sell_scores,
            bullish=False
        )

    # -----------------------------------
    # WAIT Signal
    # Choose dominant side
    # -----------------------------------

    if len(buy_scores) >= len(sell_scores):
        if len(buy_scores) < 3:
            return "Insufficient history"

        return _classify_score_trend(
            buy_scores,
            bullish=True
        )

    if len(sell_scores) < 3:
        return "Insufficient history"

    return _classify_score_trend(
        sell_scores,
        bullish=False
    )


def print_top_trending_setups() -> None:
    """
    Print strongest trending setups.
    """

    history = _read_history()

    if history.empty:
        print("No signal history available.")
        return

    symbols = sorted(
        {
            str(symbol).upper()
            for symbol in history["symbol"]
            .dropna()
            .tolist()
            if str(symbol).strip()
        }
    )

    bullish_rows = []
    bearish_rows = []

    for symbol in symbols:
        trend = get_signal_trend(symbol)

        latest = get_recent_signal_history(
            symbol,
            days=1
        )

        if latest.empty:
            continue

        row = latest.iloc[-1]

        record = {
            "symbol": symbol,
            "signal": row["signal"],
            "setup_grade": row["setup_grade"],
            "buy_score": row["buy_score"],
            "sell_score": row["sell_score"],
            "trend": trend,
        }

        if trend == "Strengthening Bullish Setup":
            bullish_rows.append(record)

        elif trend == "Strengthening Bearish Setup":
            bearish_rows.append(record)

    print("\nTop Strengthening BUY Setups")
    print("-" * 35)

    if not bullish_rows:
        print("None")
    else:
        for row in bullish_rows[:TOP_BUY_ALERT_COUNT]:
            print(
                f"{row['symbol']:<12} | "
                f"BUY | "
                f"Grade: {row['setup_grade']} | "
                f"Buy Score: {row['buy_score']} | "
                f"{row['trend']}"
            )

    print("\nTop Strengthening SELL Setups")
    print("-" * 35)

    if not bearish_rows:
        print("None")
    else:
        for row in bearish_rows[:TOP_SELL_ALERT_COUNT]:
            print(
                f"{row['symbol']:<12} | "
                f"SELL | "
                f"Grade: {row['setup_grade']} | "
                f"Sell Score: {row['sell_score']} | "
                f"{row['trend']}"
            )
