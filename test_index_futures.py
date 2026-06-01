"""
Check which stocks from each index are available as F&O futures on NFO.
"""
from kite_login import get_authenticated_client

client = get_authenticated_client()
nfo = client.instruments("NFO")

# All NFO-FUT stock names
fut_names = {
    str(i.get("name", "")).strip().upper()
    for i in nfo
    if i.get("segment") == "NFO-FUT"
}

INDICES = {
    "NIFTY 50": [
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
    "MIDCPNIFTY": [
        "ABCAPITAL","ASHOKLEY","AUBANK","BALKRISIND","BANKINDIA","BHEL","CANBK","CGPOWER",
        "CHOLAFIN","COLPAL","CONCOR","CUMMINSIND","DALBHARAT","DIXON","FEDERALBNK",
        "GLENMARK","GODREJCP","HINDPETRO","IDFCFIRSTB","INDUSTOWER","IRCTC","JINDALSTEL",
        "KALYANKJIL","KPITTECH","LICHSGFIN","LUPIN","MANKIND","MARICO","MFSL","MOTHERSON",
        "MPHASIS","NAUKRI","NMDC","OBEROIRLTY","OFSS","PAGEIND","PERSISTENT","PETRONET",
        "PIIND","POLYCAB","RECLTD","SAIL","SIEMENS","SUPREMEIND","TATAELXSI","TIINDIA",
        "TORNTPHARM","TRENT","UNIONBANK","VOLTAS",
    ],
    "NIFTYNXT50": [
        "ADANIGREEN","ADANIPOWER","ADANIENSOL","AMBUJACEM","DMART","VBL","TVSMOTOR",
        "HAVELLS","INDIGO","HAL","BEL","DLF","GODREJPROP","JSWENERGY","LODHA","LTIM",
        "MAXHEALTH","NYKAA","OFSS","OIL","PAYTM","PFC","PIDILITIND","POLICYBZR",
        "PRESTIGE","RECLTD","RVNL","SBICARD","SIEMENS","SWIGGY","TATAPOWER","TRENT",
        "UNITDSPR","VEDL","WAAREEENER","ZYDUSLIFE","ABB","BSE","CDSL","CAMS","ETERNAL",
        "HYUNDAI","JIOFIN","LICI","NHPC","NMDC","NTPC","POWERINDIA","TORNTPHARM","IOC",
    ],
}

PRIORITY_ORDER = ["NIFTY 50", "BANKNIFTY", "FINNIFTY", "NIFTYNXT50", "MIDCPNIFTY"]

seen = []
additions = {}

for index in PRIORITY_ORDER:
    stocks = INDICES[index]
    new_stocks = [s for s in stocks if s in fut_names and s not in seen]
    additions[index] = new_stocks
    seen.extend(new_stocks)

# Per-index breakdown
for index in PRIORITY_ORDER:
    stocks   = INDICES[index]
    no_fut   = [s for s in stocks if s not in fut_names]
    already  = [s for s in stocks if s in fut_names and s not in additions[index]]
    added    = additions[index]
    print(f"\n{'=' * 60}")
    print(f"{index}  (+{len(added)} new | {len(already)} already listed | {len(no_fut)} no futures)")
    print(f"{'=' * 60}")
    if added:
        print(f"  Added      : {', '.join(added)}")
    if already:
        print(f"  Duplicate  : {', '.join(already)}")
    if no_fut:
        print(f"  No futures : {', '.join(no_fut)}")

# Final combined list — futures only, no duplicates
print(f"\n{'=' * 60}")
print(f"FINAL PRIORITIZED UNIVERSE — FUTURES ONLY ({len(seen)} stocks)")
print("=" * 60)
print(", ".join(f'"{s}"' for s in seen))
