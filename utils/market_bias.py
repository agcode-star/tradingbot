# utils/market_bias.py
"""
Market bias gate — A1/A2/A3/A4 improvements.

A1: Ichimoku 75-min bias classification (split-candle: completed iloc[-2] for
    TK/chikou; current iloc[-1] for real-time price-vs-cloud).
A2: Opening gap override — shifts bias level ±1 or ±2 based on gap magnitude.
A3: Stock-to-index mapping — each stock tracked against its parent index.
A4: PCR tiebreaker for NIFTY bias when classified as NEUTRAL.
"""

import json
import logging
from pathlib import Path

import pandas as pd

from fetch_data import fetch_historical_data
from indicators import apply_all_indicators

LOGGER = logging.getLogger(__name__)

# -----------------------------------------------------------------------
# BIAS LEVEL SCALE (index 0=most bearish … 4=most bullish)
# -----------------------------------------------------------------------

BIAS_LEVELS = [
    "STRONG_BEARISH",
    "BEARISH",
    "NEUTRAL",
    "BULLISH",
    "STRONG_BULLISH",
]

GAP_MODERATE = 0.0075   # 0.75 % — shift bias ±1
GAP_STRONG   = 0.015    # 1.50 % — shift bias ±2

# -----------------------------------------------------------------------
# A3: STOCK → PARENT INDEX MAP
# Stocks not listed here default to "NIFTY".
# -----------------------------------------------------------------------

STOCK_INDEX_MAP: dict[str, str] = {
    # BANKNIFTY
    "HDFCBANK":    "BANKNIFTY",
    "ICICIBANK":   "BANKNIFTY",
    "AXISBANK":    "BANKNIFTY",
    "SBIN":        "BANKNIFTY",
    "KOTAKBANK":   "BANKNIFTY",
    "INDUSINDBK":  "BANKNIFTY",
    "IDFCFIRSTB":  "BANKNIFTY",
    "PNB":         "BANKNIFTY",
    "BANKBARODA":  "BANKNIFTY",
    "FEDERALBNK":  "BANKNIFTY",
    "AUBANK":      "BANKNIFTY",
    # FINNIFTY
    "JIOFIN":      "FINNIFTY",
    "CHOLAFIN":    "FINNIFTY",
    # NIFTYNXT50
    "NMDC":        "NIFTYNXT50",
    "ETERNAL":     "NIFTYNXT50",
    "AMBUJACEM":   "NIFTYNXT50",
    "RECLTD":      "NIFTYNXT50",
    "TATAPOWER":   "NIFTYNXT50",
    "PFC":         "NIFTYNXT50",
    "VBL":         "NIFTYNXT50",
    "DLF":         "NIFTYNXT50",
    "ADANIGREEN":  "NIFTYNXT50",
    "ADANIENSOL":  "NIFTYNXT50",
    "TVSMOTOR":    "NIFTYNXT50",
    "INDIGO":      "NIFTYNXT50",
    "BSE":         "NIFTYNXT50",
    "TRENT":       "NIFTYNXT50",
    "HAL":         "NIFTYNXT50",
    # MIDCPNIFTY
    "CANBK":       "MIDCPNIFTY",
    "ASHOKLEY":    "MIDCPNIFTY",
    "SAIL":        "MIDCPNIFTY",
    "UNIONBANK":   "MIDCPNIFTY",
    "BHEL":        "MIDCPNIFTY",
    "INDUSTOWER":  "MIDCPNIFTY",
    "GLENMARK":    "MIDCPNIFTY",
    "DIXON":       "MIDCPNIFTY",
}

# -----------------------------------------------------------------------
# A4: PCR HISTORY
# -----------------------------------------------------------------------

_PCR_HISTORY_PATH = Path(__file__).resolve().parent.parent / "logs" / "pcr_history.json"
_PCR_HISTORY_DAYS = 5


def _load_pcr_history() -> list[dict]:
    try:
        if _PCR_HISTORY_PATH.exists():
            return json.loads(_PCR_HISTORY_PATH.read_text())
    except Exception:
        pass
    return []


def _save_pcr_history(history: list[dict]) -> None:
    try:
        _PCR_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _PCR_HISTORY_PATH.write_text(json.dumps(history, indent=2))
    except Exception as exc:
        LOGGER.warning("PCR history save failed: %s", exc)


def _get_nifty_pcr(nifty_spot: float) -> float | None:
    """
    Compute ATM ± 10 PCR from live option quotes via Kite.
    Returns put_oi / call_oi, or None if unavailable.
    """
    try:
        from kite_login import get_authenticated_client
        client = get_authenticated_client()

        atm = round(nifty_spot / 50) * 50
        strikes = [atm + (i * 50) for i in range(-10, 11)]

        expiry_instruments = client.instruments("NFO")
        nifty_opts = [
            i for i in expiry_instruments
            if i.get("name") == "NIFTY"
            and i.get("instrument_type") in ("CE", "PE")
        ]
        if not nifty_opts:
            return None

        nifty_opts.sort(key=lambda x: x["expiry"])
        near_expiry = nifty_opts[0]["expiry"]

        tokens = []
        for inst in nifty_opts:
            if inst["expiry"] == near_expiry and inst["strike"] in strikes:
                tokens.append(f"NFO:{inst['tradingsymbol']}")

        if not tokens:
            return None

        quotes = client.quote(tokens)
        put_oi = call_oi = 0
        for ts, q in quotes.items():
            inst_type = ts.split(":")[1][-2:]
            oi = q.get("oi", 0) or 0
            if inst_type == "PE":
                put_oi += oi
            elif inst_type == "CE":
                call_oi += oi

        if call_oi == 0:
            return None
        return round(put_oi / call_oi, 3)

    except Exception as exc:
        LOGGER.warning("PCR fetch failed: %s", exc)
        return None


def _pcr_trend(nifty_spot: float) -> str | None:
    """
    Returns 'BULLISH', 'BEARISH', or None based on 3-day PCR trend.
    PCR rising (> 1.2 and trending up) → market expects downside → index likely bearish.
    PCR falling (< 0.8 and trending down) → calls dominate → index likely bullish.
    """
    today_str = pd.Timestamp.now().strftime("%Y-%m-%d")
    history = _load_pcr_history()

    # Remove entries older than _PCR_HISTORY_DAYS days
    cutoff = (pd.Timestamp.now() - pd.Timedelta(days=_PCR_HISTORY_DAYS)).strftime("%Y-%m-%d")
    history = [h for h in history if h["date"] >= cutoff]

    # Add today's reading if not already present
    today_entries = [h for h in history if h["date"] == today_str]
    if not today_entries:
        pcr = _get_nifty_pcr(nifty_spot)
        if pcr is not None:
            history.append({"date": today_str, "pcr": pcr})
            _save_pcr_history(history)

    if len(history) < 2:
        return None

    history.sort(key=lambda x: x["date"])
    recent = [h["pcr"] for h in history[-3:]]
    latest = recent[-1]

    if latest > 1.2 and all(recent[i] <= recent[i + 1] for i in range(len(recent) - 1)):
        return "BEARISH"
    if latest < 0.8 and all(recent[i] >= recent[i + 1] for i in range(len(recent) - 1)):
        return "BULLISH"
    return None


# -----------------------------------------------------------------------
# A1: BIAS CLASSIFICATION (split-candle)
# -----------------------------------------------------------------------

def _classify_bias(completed: pd.Series, current: pd.Series) -> str:
    """
    completed = iloc[-2] — stable completed candle (TK cross, chikou)
    current   = iloc[-1] — partial candle (real-time price vs cloud)
    """
    close = current["close"]

    span_a = completed.get("senkou_span_a")
    span_b = completed.get("senkou_span_b")
    tenkan = completed.get("tenkan_sen")
    kijun  = completed.get("kijun_sen")
    chikou = completed.get("chikou_span")

    if any(pd.isna(v) for v in [span_a, span_b, tenkan, kijun]):
        return "NEUTRAL"

    cloud_top    = max(span_a, span_b)
    cloud_bottom = min(span_a, span_b)
    above_cloud  = close > cloud_top
    below_cloud  = close < cloud_bottom
    tk_bullish   = tenkan > kijun
    tk_bearish   = tenkan < kijun

    chikou_bullish = (chikou > 0) if pd.notna(chikou) else False
    chikou_bearish = (chikou < 0) if pd.notna(chikou) else False

    if above_cloud and tk_bullish and chikou_bullish:
        return "STRONG_BULLISH"
    if above_cloud and tk_bullish:
        return "BULLISH"
    if below_cloud and tk_bearish and chikou_bearish:
        return "STRONG_BEARISH"
    if below_cloud and tk_bearish:
        return "BEARISH"
    return "NEUTRAL"


# -----------------------------------------------------------------------
# A2: GAP OVERRIDE
# -----------------------------------------------------------------------

def _apply_gap_override(bias: str, gap_pct: float) -> str:
    idx = BIAS_LEVELS.index(bias)

    if gap_pct >= GAP_STRONG:
        shift = +2
    elif gap_pct >= GAP_MODERATE:
        shift = +1
    elif gap_pct <= -GAP_STRONG:
        shift = -2
    elif gap_pct <= -GAP_MODERATE:
        shift = -1
    else:
        shift = 0

    new_idx = max(0, min(len(BIAS_LEVELS) - 1, idx + shift))
    return BIAS_LEVELS[new_idx]


# -----------------------------------------------------------------------
# INDEX BIAS
# -----------------------------------------------------------------------

def get_index_bias(index_name: str) -> tuple[str, float]:
    """
    Fetch 75-min data for index_name, classify Ichimoku bias, apply gap override.
    Returns (bias, spot_price).
    fetch_historical_data uses the existing futures_mapper automatically.
    """
    df = fetch_historical_data(index_name, interval="75minute", days=20)

    if df.empty or len(df) < 3:
        LOGGER.warning("%s: Insufficient 75-min data for bias", index_name)
        return "NEUTRAL", 0.0

    df = apply_all_indicators(df)

    completed = df.iloc[-2]
    current   = df.iloc[-1]

    bias = _classify_bias(completed, current)

    prev_close = float(completed["close"])
    open_price = float(current["open"])
    gap_pct    = (open_price - prev_close) / prev_close if prev_close != 0 else 0.0

    bias = _apply_gap_override(bias, gap_pct)
    spot = float(current["close"])

    LOGGER.info("%s: bias=%s gap=%.3f%% spot=%.2f", index_name, bias, gap_pct * 100, spot)
    return bias, spot


# -----------------------------------------------------------------------
# ALL MARKET BIASES (A3 + A4)
# -----------------------------------------------------------------------

ALL_INDICES = ["NIFTY", "BANKNIFTY", "FINNIFTY", "NIFTYNXT50", "MIDCPNIFTY"]


def get_market_biases() -> dict[str, str]:
    """
    Returns {index_name: bias} for all 5 parent indices.
    PCR tiebreaker is applied to NIFTY when it classifies as NEUTRAL.
    """
    biases: dict[str, str] = {}
    nifty_spot = 0.0

    for index in ALL_INDICES:
        try:
            bias, spot = get_index_bias(index)
            biases[index] = bias
            if index == "NIFTY":
                nifty_spot = spot
        except Exception as exc:
            LOGGER.warning("%s: bias fetch failed — defaulting to NEUTRAL: %s", index, exc)
            biases[index] = "NEUTRAL"

    # A4: PCR tiebreaker — only applies when NIFTY is NEUTRAL
    if biases.get("NIFTY") == "NEUTRAL" and nifty_spot > 0:
        try:
            pcr_signal = _pcr_trend(nifty_spot)
            if pcr_signal == "BULLISH":
                biases["NIFTY"] = "BULLISH"
                LOGGER.info("NIFTY: PCR tiebreaker → BULLISH")
            elif pcr_signal == "BEARISH":
                biases["NIFTY"] = "BEARISH"
                LOGGER.info("NIFTY: PCR tiebreaker → BEARISH")
        except Exception as exc:
            LOGGER.warning("PCR tiebreaker failed: %s", exc)

    return biases


# -----------------------------------------------------------------------
# SIGNAL FILTER (A1 gate)
# -----------------------------------------------------------------------

def should_filter_signal(
    symbol: str,
    signal: str,
    grade: str,
    biases: dict[str, str],
) -> bool:
    """
    Returns True if the signal should be suppressed given the parent index bias.

    STRONG_BULLISH → block ALL SELL signals
    BULLISH        → block Grade-B SELL signals (Grade A divergences allowed)
    NEUTRAL        → no filtering
    BEARISH        → block Grade-B BUY signals (Grade A divergences allowed)
    STRONG_BEARISH → block ALL BUY signals
    """
    if signal not in ("BUY", "SELL"):
        return False

    parent_index = STOCK_INDEX_MAP.get(symbol.strip().upper(), "NIFTY")
    bias = biases.get(parent_index, "NEUTRAL")

    if bias == "STRONG_BULLISH" and signal == "SELL":
        return True
    if bias == "BULLISH" and signal == "SELL" and grade != "A":
        return True
    if bias == "STRONG_BEARISH" and signal == "BUY":
        return True
    if bias == "BEARISH" and signal == "BUY" and grade != "A":
        return True

    return False
