import logging
import time
from typing import Any

from fetch_data import FetchDataError, fetch_historical_data
from indicators import IndicatorError, apply_all_indicators
from signal_tracker import get_signal_trend, save_scan_results, save_single_signal
from strategy import StrategyError, generate_trade_signal
from strategy_config import *
from trade_logger import log_trade, TradeLoggerError
from trade_levels import calculate_trade_levels, TradeLevelsError
#from universe import get_fo_symbols
#from kite_login import get_kite_client

LOGGER = logging.getLogger(__name__)

GRADE_PRIORITY = {
    "A": 0,
    "B": 1,
    "AVOID": 2,
}

SIGNAL_PRIORITY = {
    "BUY": 0,
    "SELL": 1,
    "WAIT": 2,
}

TOP_TRADE_TRENDS = {
    "Strengthening Bullish Setup",
    "Strengthening Bearish Setup",
    "Major Bullish Reversal",
    "Major Bearish Reversal",
    "Fresh Bullish Breakout",
    "Fresh Bearish Breakdown",
    "Bullish Reversal Setup",
    "Bearish Reversal Setup",
}


class ScannerError(Exception):
    pass
'''def get_stock_universe() -> list[str]:
    return [
        "RELIANCE","HDFCBANK","ICICIBANK","SBIN","INFY","TCS","LT",
    ]'''

def get_stock_universe() -> list[str]:
    # 70 stocks filtered by OI Value > ₹2,000 Cr (liquidity_report.csv — May 2026)
    # Re-run liquidity_check.py first week after each monthly expiry to refresh
    return [
        # NIFTY 50 (40)
        "HDFCBANK", "ICICIBANK", "RELIANCE", "BHARTIARTL", "INFY",
        "TCS", "SBIN", "AXISBANK", "JSWSTEEL", "LT",
        "WIPRO", "KOTAKBANK", "BAJFINANCE", "ADANIENT", "TATASTEEL",
        "NTPC", "BEL", "ONGC", "POWERGRID", "COALINDIA",
        "HDFCLIFE", "HCLTECH", "SHRIRAMFIN", "INDUSINDBK", "HINDALCO",
        "ADANIPORTS", "SUNPHARMA", "DRREDDY", "TECHM", "HINDUNILVR",
        "M&M", "GRASIM", "CIPLA", "ASIANPAINT", "TITAN",
        "HEROMOTOCO", "MARUTI", "BAJAJ-AUTO", "ULTRACEMCO", "ITC",
        # BANKNIFTY (5)
        "IDFCFIRSTB", "PNB", "BANKBARODA", "FEDERALBNK", "AUBANK",
        # FINNIFTY (2)
        "JIOFIN", "CHOLAFIN",
        # NIFTYNXT50 (15)
        "NMDC", "ETERNAL", "AMBUJACEM", "RECLTD", "TATAPOWER",
        "PFC", "VBL", "DLF", "ADANIGREEN", "ADANIENSOL",
        "TVSMOTOR", "INDIGO", "BSE", "TRENT", "HAL",
        # MIDCPNIFTY (8)
        "CANBK", "ASHOKLEY", "SAIL", "UNIONBANK", "BHEL",
        "INDUSTOWER", "GLENMARK", "DIXON",
    ]

''' Future stock List
stocks = [
    "RELIANCE","HDFCBANK","BHARTIARTL","SBIN","ICICIBANK","TCS","BAJFINANCE","LT",
    "HINDUNILVR","LICI","INFY","SUNPHARMA","ADANIPOWER","MARUTI","ITC","AXISBANK",
    "TITAN","NTPC","M&M","ADANIPORTS","ONGC","ULTRACEMCO","HCLTECH","BEL","ADANIENT",
    "JSWSTEEL","DMART","COALINDIA","POWERGRID","HAL","NESTLEIND","BAJAJFINSV",
    "BAJAJ-AUTO","TATASTEEL","HINDZINC","ETERNAL","ASIANPAINT","HINDALCO",
    "SHRIRAMFIN","WIPRO","ADANIGREEN","IOC","EICHERMOT","GRASIM","SBILIFE","VBL",
    "DIVISLAB","INDIGO","TVSMOTOR","ADANIENSOL","JIOFIN","ABB","POWERINDIA","BSE",
    "PFC","HYUNDAI","TRENT","CUMMINSIND","DLF","TECHM","TATAPOWER","TORNTPHARM",
    "PIDILITIND","SOLARINDS","BRITANNIA","MUTHOOTFIN","BANKBARODA","IRFC","SIEMENS",
    "CHOLAFIN","BPCL","CGPOWER","MOTHERSON","UNIONBANK","HDFCLIFE","LTM","TMPV",
    "PNB","JINDALSTEL","BHEL","CANBK","POLYCAB","HDFCAMC","INDIANB","BAJAJHLDNG",
    "TATACONSUM","IDEA","DRREDDY","AMBUJACEM","MAZDOCK","APOLLOHOSP","GODREJCP",
    "INDUSTOWER","GAIL","VEDL","BOSCHLTD","CIPLA","LUPIN","HEROMOTOCO","GMRAIRPORT",
    "MARICO","JSWENERGY","MAXHEALTH","UNITDSPR","ASHOKLEY","RECLTD","MANKIND",
    "INDHOTEL","ABCAPITAL","BHARATFORG","ZYDUSLIFE","WAAREEENER","LODHA","ICICIGI",
    "SHREECEM","OFSS","NHPC","AUROPHARMA","OIL","HINDPETRO","NMDC","DABUR","HAVELLS",
    "POLICYBZR","SAIL","KOTAKBANK","SUZLON","AUBANK","NYKAA","MCX","PERSISTENT",
    "SRF","SWIGGY","ICICIPRULI","NATIONALUM","INDUSINDBK","FEDERALBNK","PAYTM","LTF",
    "FORTIS","GLENMARK","DIXON","ALKEM","NAM-INDIA","UNOMINDA","BANKINDIA",
    "PHOENIXLTD","NAUKRI","YESBANK","RVNL","SBICARD","PRESTIGE","OBEROIRLTY",
    "IDFCFIRSTB","LAURUSLABS","BIOCON","VMM","TIINDIA","COLPAL","GODREJPROP","MFSL",
    "UPL","APLAPOLLO","BDL","PATANJALI","MOTILALOFS","VOLTAS","KEI","PIIND",
    "PREMIERENE","SUPREMEIND","COCHINSHIP","MPHASIS","KALYANKJIL","360ONE",
    "PETRONET","ASTRAL","PAGEIND","COFORGE","CONCOR","IREDA","SONACOMS",
    "BLUESTARCO","DALBHARAT","GODFRYPHLP","DELHIVERY","BANDHANBNK","JUBLFOOD",
    "EXIDEIND","LICHSGFIN","AMBER","ANGELONE","MANAPPURAM","PNBHOUSING","KAYNES",
    "CDSL","FORCEMOT","TATAELXSI","NBCC","NUVAMA","KPITTECH","RBLBANK","CAMS",
    "CROMPTON","INOXWIND","SAMMAANCAP","KFINTECH","PGEL","IEX","BANKNIFTY","NIFTY"
]'''
'''def get_stock_universe(kite=None) -> list[str]:
    """
    Returns stock universe.
    Uses F&O list if kite provided,
    otherwise falls back to static list.
    """

    # ✅ Dynamic universe
    if kite is not None:
        try:
            symbols = get_fo_symbols(kite)

            # Optional: limit size (important)
            return symbols[:80]

        except Exception as e:
            print(f"F&O fetch failed: {e}")

    # 🔁 Fallback (your current list)
    return [
        "RELIANCE","HDFCBANK","ICICIBANK","SBIN","INFY","TCS","LT",
        "AXISBANK","KOTAKBANK","BHARTIARTL","ITC","ASIANPAINT",
        "HCLTECH","MARUTI","ULTRACEMCO","SUNPHARMA","TITAN",
        "BAJFINANCE","BAJAJFINSV","M&M","WIPRO","TECHM",
        "NESTLEIND","POWERGRID","NTPC","TATASTEEL","JSWSTEEL",
        "HINDALCO","ADANIPORTS","ONGC","COALINDIA","GRASIM",
        "INDUSINDBK","DRREDDY","CIPLA","DIVISLAB","EICHERMOT",
        "HEROMOTOCO","BPCL", "HINDUNILVR", "LICI", "ADANIPOWER", "ADANIENT",
        "BEL", "HAL", "DMART", "BAJAJ-AUTO",
        "HINDZINC", "SHRIRAMFIN", "ADANIGREEN", "IOC",
        "SBILIFE", "VBL", "ADANIENSOL", "TVSMOTOR"
    ]'''


def _normalize_signal_result(symbol: str, payload: dict[str, str]) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "signal": payload.get("signal", "WAIT"),
        "setup_grade": payload.get("setup_grade", "AVOID"),
        "reason": payload.get("reason", "No reason available."),
    }


def scan_single_stock(symbol: str) -> dict[str, Any]:
    symbol = symbol.strip().upper()

    if not symbol:
        raise ScannerError("Symbol cannot be empty.")

    LOGGER.info(f"Scanning {symbol}")

    # -----------------------------
    # FETCH DATA
    # -----------------------------

    daily = fetch_historical_data(
        symbol=symbol,
        interval="day",
        days=DAILY_LOOKBACK_DAYS,
    )

    if daily.empty:
        raise ScannerError(f"No daily data for {symbol}")

    intraday = fetch_historical_data(
        symbol=symbol,
        interval="75minute",
        days=INTRADAY_LOOKBACK_DAYS,
    )

    if intraday.empty:
        raise ScannerError(f"No 75-min data for {symbol}")

    # -----------------------------
    # INDICATORS
    # -----------------------------

    df_daily = apply_all_indicators(daily)
    df_75min = apply_all_indicators(intraday)

    # -----------------------------
    # SIGNAL
    # -----------------------------

    payload = generate_trade_signal(
        df_daily=df_daily,
        df_75min=df_75min,
    )

    result = _normalize_signal_result(symbol, payload)

    signal = result["signal"]

    # -----------------------------
    # TREND (compute once)
    # Save today's signal first so get_signal_trend
    # reads [Day-2, Day-1, Today] not [Day-3, Day-2, Day-1]
    # -----------------------------

    save_single_signal(result)
    trend = get_signal_trend(symbol)
    result["trend"] = trend

    # -----------------------------
    # TRADE LEVELS + RISK FILTER
    # -----------------------------

    trade_levels = None

    if signal in ["BUY", "SELL"]:
        try:
            levels = calculate_trade_levels(df_75min, signal)

            risk_pct = levels["risk"] / levels["entry"]

            if risk_pct <= 0.05:
                trade_levels = levels

                # store for CSV (future step)
                result["entry"] = levels["entry"]
                result["sl"] = levels["sl"]
                result["t1"] = levels["t1"]
                result["t2"] = levels["t2"]
                result["risk"] = levels["risk"]

            else:
                LOGGER.info(
                    f"{symbol}: Skipped (Risk too high: {round(risk_pct*100,2)}%)"
                )

        except TradeLevelsError as e:
            LOGGER.warning(
                f"{symbol}: Trade level calc failed → {str(e)}"
            )

    result["trade_levels"] = trade_levels

    return result


def _sort_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        results,
        key=lambda x: (
            SIGNAL_PRIORITY.get(x["signal"], 99),
            GRADE_PRIORITY.get(x["setup_grade"], 99),
            x["symbol"],
        ),
    )


def _partition_results(results):
    return (
        _sort_results([r for r in results if r["signal"] == "BUY"]),
        _sort_results([r for r in results if r["signal"] == "SELL"]),
        _sort_results([r for r in results if r["signal"] == "WAIT"]),
    )


def _format_result(result: dict[str, Any]) -> str:
    output = (
        f"{result['symbol']:<12} | "
        f"{result['signal']:<5} | "
        f"Grade: {result['setup_grade']:<6}\n"
        f"Trend: {result.get('trend','N/A')}\n"
        f"Reason: {result['reason']}"
    )

    levels = result.get("trade_levels")

    if levels:
        output += (
            f"\nEntry: {levels['entry']:<8}"
            f"\nSL   : {levels['sl']:<8}"
            f"\nT1   : {levels['t1']:<8}"
            f"\nT2   : {levels['t2']:<8}"
        )

    return output


def _print_section(title, results):
    print(f"\n{title}")
    print("-" * len(title))

    if not results:
        print("None")
        return

    for r in results:
        print(_format_result(r))


def run_market_scan(show_wait=True) -> dict[str, Any]:
    start = time.time()

    universe = get_stock_universe()
    results, failures = [], []

    print("\nStarting Market Scan...")
    print("=" * 70)

    for i, symbol in enumerate(universe, 1):
        try:
            print(f"Scanning ({i}/{len(universe)}) → {symbol}")
            results.append(scan_single_stock(symbol))

        except (FetchDataError, IndicatorError, StrategyError, ScannerError) as e:
            LOGGER.exception(f"Scan failed for {symbol}: {e}")
            failures.append({"symbol": symbol, "error": str(e)})

        except Exception as e:
            LOGGER.exception(f"Unexpected failure for {symbol}: {e}")
            failures.append({"symbol": symbol, "error": str(e)})

    buy, sell, wait = _partition_results(results)

    # -----------------------------------
    # STEP 3 — TOP TRADE FILTER
    # -----------------------------------

    VALID_TRENDS = [
        "Strengthening Bullish Setup",
        "Strengthening Bearish Setup",
        "Major Bullish Reversal",
        "Major Bearish Reversal",
        "Fresh Bullish Breakout",
        "Fresh Bearish Breakdown",
        "Bullish Reversal Setup",
        "Bearish Reversal Setup",
    ]

    top_trades = [
        r for r in results
        if (
            r["setup_grade"] == "A"
            and r.get("trend") in VALID_TRENDS
            and r.get("trade_levels") is not None
            and r.get("trend") != "Insufficient history"
        )
    ]

    top_buy = [r for r in top_trades if r["signal"] == "BUY"]
    top_sell = [r for r in top_trades if r["signal"] == "SELL"]

    for trade in top_buy + top_sell:
        try:
            log_trade(trade)
        except TradeLoggerError as exc:
            LOGGER.warning(
                f"{trade['symbol']}: Trade logging failed -> {str(exc)}"
            )

    print("\n" + "=" * 70)
    print("FINAL MARKET SCAN RESULTS")
    print("=" * 70)

    _print_section("BUY Candidates 🚀", buy)
    _print_section("SELL Candidates 🔻", sell)

    if show_wait:
        _print_section("WAIT Candidates ⏳", wait)

    print("\n" + "=" * 38)
    print("TOP TRADES")
    print("=" * 10)

    _print_section("TOP BUY 🚀", _sort_results(top_buy))
    _print_section("TOP SELL 🔻", _sort_results(top_sell))

    if failures:
        print("\nScan Failures")
        print("-" * 30)
        for f in failures:
            print(f"{f['symbol']:<12} | {f['error']}")

    print("\n" + "=" * 70)
    print(f"Total Scan Time: {round(time.time()-start,2)} seconds")
    print("=" * 70)

    return {
        "buy_candidates": buy,
        "sell_candidates": sell,
        "wait_candidates": wait,
        "failures": failures,
    }


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    results = run_market_scan(show_wait=True)
    save_scan_results(results)
    print("Signal history updated successfully.")
