from pathlib import Path
import pandas as pd


BASE_DIR = Path(__file__).resolve().parent
TRADE_LOG_PATH = BASE_DIR / "trade_log.csv"

RESULT_STATUS_WIN = "WIN"
RESULT_STATUS_LOSS = "LOSS"

MIN_SAMPLE_SIZE = 5  # important for reliability


class PerformanceAnalyzerError(Exception):
    """Raised when trade performance cannot be analyzed safely."""


# -----------------------------------
# LOAD + CLEAN
# -----------------------------------

def _load_trade_log() -> pd.DataFrame:
    if not TRADE_LOG_PATH.exists():
        raise PerformanceAnalyzerError("trade_log.csv does not exist.")

    trade_log = pd.read_csv(TRADE_LOG_PATH)

    required_columns = [
        "trend", "result_status",
        "entry", "sl", "t1"
    ]

    missing_columns = [
        column for column in required_columns
        if column not in trade_log.columns
    ]

    if missing_columns:
        raise PerformanceAnalyzerError(
            f"Missing required columns: {', '.join(missing_columns)}"
        )

    trade_log["trend"] = (
        trade_log["trend"]
        .astype("string")
        .fillna("Unknown")
    )

    trade_log["result_status"] = (
        trade_log["result_status"]
        .astype("string")
        .str.upper()
        .str.strip()
    )

    for col in ["entry", "sl", "t1"]:
        trade_log[col] = pd.to_numeric(
            trade_log[col],
            errors="coerce"
        )

    return trade_log


# -----------------------------------
# CORE METRICS
# -----------------------------------

def _calculate_win_rate(wins: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round((wins / total) * 100, 2)


def _calculate_rr(entry, sl, t1):
    if pd.isna(entry) or pd.isna(sl) or pd.isna(t1):
        return None

    risk = abs(entry - sl)
    reward = abs(t1 - entry)

    if risk == 0:
        return None

    return reward / risk


def _calculate_expectancy(win_rate, avg_rr):
    """
    Expectancy formula:

    EV = (Win% * RR) - (Loss% * 1)

    Assumes 1R risk per trade.
    """
    loss_rate = 1 - win_rate

    return round((win_rate * avg_rr) - (loss_rate * 1), 3)


# -----------------------------------
# MAIN ANALYSIS
# -----------------------------------

def analyze_performance(return_dict=False):
    """
    Analyze trade performance and print summary.
    Optionally return structured result.
    """

    trade_log = _load_trade_log()

    # Only CLOSED trades
    closed = trade_log[
        trade_log["result_status"].isin(
            [RESULT_STATUS_WIN, RESULT_STATUS_LOSS]
        )
    ].copy()

    if closed.empty:
        print("No closed trades available.")
        return {} if return_dict else None

    # -----------------------------------
    # Overall Stats
    # -----------------------------------

    total_trades = len(closed)
    wins = int((closed["result_status"] == RESULT_STATUS_WIN).sum())
    losses = int((closed["result_status"] == RESULT_STATUS_LOSS).sum())

    win_rate_pct = _calculate_win_rate(wins, total_trades)
    win_rate = win_rate_pct / 100

    # RR calculation
    closed["rr"] = closed.apply(
        lambda row: _calculate_rr(
            row["entry"],
            row["sl"],
            row["t1"]
        ),
        axis=1
    )

    avg_rr = round(closed["rr"].dropna().mean(), 2)

    expectancy = _calculate_expectancy(win_rate, avg_rr)

    # -----------------------------------
    # Trend Analysis
    # -----------------------------------

    trend_summary = (
        closed.assign(
            is_win=closed["result_status"] == RESULT_STATUS_WIN
        )
        .groupby("trend", dropna=False)
        .agg(
            total_trades=("result_status", "count"),
            wins=("is_win", "sum"),
            avg_rr=("rr", "mean"),
        )
        .reset_index()
    )

    trend_summary["wins"] = trend_summary["wins"].astype(int)
    trend_summary["win_rate"] = trend_summary.apply(
        lambda row: _calculate_win_rate(
            int(row["wins"]),
            int(row["total_trades"])
        ),
        axis=1,
    )

    trend_summary["avg_rr"] = trend_summary["avg_rr"].round(2)

    # -----------------------------------
    # FILTER LOW SAMPLE SIZE
    # -----------------------------------

    filtered_trends = trend_summary[
        trend_summary["total_trades"] >= MIN_SAMPLE_SIZE
    ]

    if filtered_trends.empty:
        best_trend = "Not enough data"
    else:
        best_row = filtered_trends.sort_values(
            by=["win_rate", "avg_rr", "total_trades"],
            ascending=[False, False, False]
        ).iloc[0]

        best_trend = f"{best_row['trend']} → {best_row['win_rate']}% (RR: {best_row['avg_rr']})"

    # -----------------------------------
    # OUTPUT
    # -----------------------------------

    print("\n===== PERFORMANCE SUMMARY =====")
    print(f"Total Trades : {total_trades}")
    print(f"Wins         : {wins}")
    print(f"Losses       : {losses}")
    print(f"Win Rate     : {win_rate_pct}%")
    print(f"Avg RR       : {avg_rr}")
    print(f"Expectancy   : {expectancy}")
    print("\nBest Trend:")
    print(best_trend)

    print("\n===== TREND BREAKDOWN =====")
    print(trend_summary.sort_values(
        by="win_rate", ascending=False
    ))

    # -----------------------------------
    # RETURN STRUCTURED DATA
    # -----------------------------------

    if return_dict:
        return {
            "total_trades": total_trades,
            "wins": wins,
            "losses": losses,
            "win_rate": win_rate_pct,
            "avg_rr": avg_rr,
            "expectancy": expectancy,
            "trend_summary": trend_summary,
        }
