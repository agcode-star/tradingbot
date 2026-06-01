"""
Fetches live OI and volume for all index stocks (futures only),
prioritized by NIFTY → BANKNIFTY → FINNIFTY → NIFTYNXT50 → MIDCPNIFTY.
Saves to liquidity_report.csv sorted by OI descending.

WHEN TO RUN:
- Best time : First week after monthly expiry (new contract OI has stabilized)
- Avoid     : Last week before expiry — OI artificially low as traders roll positions
- Avoid     : Expiry day itself — OI collapses, results unreliable
- Frequency : Once a month is sufficient; rankings rarely change significantly day-to-day

WHAT THE RESULTS MEAN:
- oi_value_cr > 2000 : Highly liquid — tight spreads, safe for day trading
- oi_value_cr 1000-2000 : Moderate — tradeable but watch for slippage
- oi_value_cr < 1000  : Illiquid — avoid for intraday F&O trading
- volume             : Intraday contracts traded — run during market hours for live value

Run during market hours for live data:
    python liquidity_check.py
"""
import logging
from pathlib import Path

import pandas as pd

from kite_login import get_authenticated_client

logging.basicConfig(level=logging.WARNING)
LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_PATH = BASE_DIR / "liquidity_report.csv"

ALL_INDICES = {
    "NIFTY50": [
        "RELIANCE","HDFCBANK","ICICIBANK","SBIN","INFY","TCS","LT","AXISBANK","KOTAKBANK",
        "BHARTIARTL","ITC","ASIANPAINT","HCLTECH","MARUTI","ULTRACEMCO","SUNPHARMA","TITAN",
        "BAJFINANCE","BAJAJFINSV","M&M","WIPRO","TECHM","NESTLEIND","POWERGRID","NTPC",
        "TATASTEEL","JSWSTEEL","HINDALCO","ADANIPORTS","ONGC","COALINDIA","GRASIM",
        "INDUSINDBK","DRREDDY","CIPLA","DIVISLAB","EICHERMOT","HEROMOTOCO","BPCL",
        "HINDUNILVR","BEL","SHRIRAMFIN","ADANIENT","BAJAJ-AUTO","SBILIFE",
        "TATAMOTORS","TATACONSUM","BRITANNIA","APOLLOHOSP","HDFCLIFE",
    ],
    "BANKNIFTY": [
        "HDFCBANK","ICICIBANK","SBIN","AXISBANK","KOTAKBANK","INDUSINDBK",
        "BANDHANBNK","FEDERALBNK","IDFCFIRSTB","AUBANK","PNB","BANKBARODA",
    ],
    "FINNIFTY": [
        "HDFCBANK","ICICIBANK","SBIN","AXISBANK","KOTAKBANK","BAJFINANCE","BAJAJFINSV",
        "SBILIFE","HDFCLIFE","ICICIGI","ICICIPRULI","SHRIRAMFIN","MUTHOOTFIN","CHOLAFIN",
        "INDUSINDBK","FEDERALBNK","IDFCFIRSTB","PNBHOUSING","AUBANK","JIOFIN",
    ],
    "NIFTYNXT50": [
        "ADANIGREEN","ADANIPOWER","ADANIENSOL","AMBUJACEM","DMART","VBL","TVSMOTOR",
        "HAVELLS","INDIGO","HAL","BEL","DLF","GODREJPROP","JSWENERGY","LODHA","LTIM",
        "MAXHEALTH","NYKAA","OFSS","OIL","PAYTM","PFC","PIDILITIND","POLICYBZR",
        "PRESTIGE","RECLTD","RVNL","SBICARD","SIEMENS","SWIGGY","TATAPOWER","TRENT",
        "UNITDSPR","VEDL","WAAREEENER","ZYDUSLIFE","ABB","BSE","CDSL","CAMS","ETERNAL",
        "HYUNDAI","JIOFIN","LICI","NHPC","NMDC","NTPC","POWERINDIA","TORNTPHARM","IOC",
    ],
    "MIDCPNIFTY": [
        "ABCAPITAL","ASHOKLEY","AUBANK","BALKRISIND","BANKINDIA","BHEL","CANBK","CGPOWER",
        "CHOLAFIN","COLPAL","CONCOR","CUMMINSIND","DALBHARAT","DIXON","FEDERALBNK",
        "GLENMARK","GODREJCP","HINDPETRO","IDFCFIRSTB","INDUSTOWER","IRCTC","JINDALSTEL",
        "KALYANKJIL","KPITTECH","LICHSGFIN","LUPIN","MANKIND","MARICO","MFSL","MOTHERSON",
        "MPHASIS","NAUKRI","NMDC","OBEROIRLTY","OFSS","PAGEIND","PERSISTENT","PETRONET",
        "PIIND","POLYCAB","RECLTD","SAIL","SIEMENS","SUPREMEIND","TATAELXSI","TIINDIA",
        "TORNTPHARM","TRENT","UNIONBANK","VOLTAS",
    ],
}

PRIORITY_ORDER = ["NIFTY50", "BANKNIFTY", "FINNIFTY", "NIFTYNXT50", "MIDCPNIFTY"]


def _build_universe(fut_names: set) -> list[dict]:
    seen = set()
    universe = []
    for index in PRIORITY_ORDER:
        for symbol in ALL_INDICES[index]:
            if symbol not in seen and symbol in fut_names:
                universe.append({"symbol": symbol, "index": index})
                seen.add(symbol)
    return universe


def _get_active_futures_contract(symbol: str, nfo: list) -> dict | None:
    futures = [
        i for i in nfo
        if str(i.get("name", "")).upper() == symbol.upper()
        and i.get("segment") == "NFO-FUT"
    ]
    if not futures:
        return None
    futures = sorted(futures, key=lambda x: x["expiry"])
    today = pd.Timestamp.today().normalize()
    expiry = pd.Timestamp(futures[0]["expiry"]).normalize()
    days_to_expiry = len(pd.bdate_range(today, expiry)) - 1
    return futures[1] if days_to_expiry <= 3 and len(futures) > 1 else futures[0]


def run_liquidity_check():
    client = get_authenticated_client()

    print("\nFetching NFO instruments...")
    nfo = client.instruments("NFO")
    fut_names = {
        str(i.get("name", "")).strip().upper()
        for i in nfo
        if i.get("segment") == "NFO-FUT"
    }

    universe = _build_universe(fut_names)
    print(f"Universe: {len(universe)} stocks with futures\n")

    # Build token → symbol map and collect tokens in batches of 500
    token_map = {}
    skipped = []

    for entry in universe:
        symbol = entry["symbol"]
        contract = _get_active_futures_contract(symbol, nfo)
        if contract is None:
            skipped.append(symbol)
            continue
        token_map[int(contract["instrument_token"])] = {
            "symbol":    symbol,
            "index":     entry["index"],
            "tradingsymbol": contract["tradingsymbol"],
            "expiry":    str(contract["expiry"]),
            "lot_size":  int(contract.get("lot_size", 1)),
        }

    print(f"Fetching live quotes for {len(token_map)} contracts...")

    # Kite quote API accepts max 500 tokens per call
    tokens = list(token_map.keys())
    quotes = {}
    for i in range(0, len(tokens), 500):
        batch = tokens[i:i + 500]
        try:
            quotes.update(client.quote(batch))
        except Exception as exc:
            LOGGER.warning(f"Quote batch {i//500 + 1} failed: {exc}")

    rows = []
    for token, meta in token_map.items():
        q = quotes.get(str(token)) or quotes.get(token, {})
        oi     = q.get("oi", 0) or 0
        volume = q.get("volume", 0) or 0
        ltp    = q.get("last_price", 0) or 0

        rows.append({
            "symbol":        meta["symbol"],
            "index":         meta["index"],
            "tradingsymbol": meta["tradingsymbol"],
            "expiry":        meta["expiry"],
            "lot_size":      meta["lot_size"],
            "ltp":           ltp,
            "oi":            oi,
            "volume":        volume,
            "oi_contracts":  oi,
            "oi_value_cr":   round(oi * ltp / 1e7, 2) if ltp else None,
        })

    df = pd.DataFrame(rows).sort_values("oi", ascending=False).reset_index(drop=True)
    df.index += 1

    # Console output
    print(f"\n{'Rank':<5} {'Symbol':<14} {'Index':<12} {'LTP':>8} {'OI':>12} {'Volume':>10} {'OI Value(Cr)':>13}")
    print("-" * 70)
    for rank, row in df.iterrows():
        print(
            f"{rank:<5} {row['symbol']:<14} {row['index']:<12} "
            f"{row['ltp']:>8.2f} {int(row['oi']):>12,} "
            f"{int(row['volume']):>10,} {str(row['oi_value_cr']):>13}"
        )

    if skipped:
        print(f"\nNo futures found for: {', '.join(skipped)}")

    df.to_csv(OUTPUT_PATH, index=True, index_label="rank")
    print(f"\nSaved → {OUTPUT_PATH.name}")


if __name__ == "__main__":
    run_liquidity_check()
