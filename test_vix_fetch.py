"""
Quick test to check if India VIX is fetchable via Kite API.
"""
from datetime import datetime, timedelta
from kite_login import get_authenticated_client

client = get_authenticated_client()

# Try common VIX symbol variations on NSE
VIX_VARIANTS = ["INDIA VIX", "INDIAVIX", "NIFTY VIX", "NVIX"]

print("Searching for VIX in NSE instruments...")
nse_instruments = client.instruments("NSE")
matches = [
    i for i in nse_instruments
    if any(v in str(i.get("tradingsymbol", "")).upper() or
           v in str(i.get("name", "")).upper()
           for v in VIX_VARIANTS)
]

if matches:
    print(f"\nFound {len(matches)} match(es):")
    for m in matches:
        print(f"  tradingsymbol: {m.get('tradingsymbol'):<20} name: {m.get('name'):<20} token: {m.get('instrument_token')}")
else:
    print("No VIX instruments found on NSE. Trying NFO...")
    nfo_instruments = client.instruments("NFO")
    matches = [
        i for i in nfo_instruments
        if any(v in str(i.get("tradingsymbol", "")).upper() or
               v in str(i.get("name", "")).upper()
               for v in VIX_VARIANTS)
    ]
    if matches:
        print(f"\nFound {len(matches)} match(es) in NFO:")
        for m in matches:
            print(f"  tradingsymbol: {m.get('tradingsymbol'):<20} name: {m.get('name'):<20} token: {m.get('instrument_token')}")
    else:
        print("VIX not found in NFO either.")

# If found, try fetching historical data
if matches:
    token = int(matches[0]["instrument_token"])
    symbol = matches[0]["tradingsymbol"]
    print(f"\nAttempting to fetch 15-min historical data for {symbol} (token: {token})...")
    try:
        records = client.historical_data(
            instrument_token=token,
            from_date=datetime.now() - timedelta(days=5),
            to_date=datetime.now(),
            interval="15minute",
            continuous=False,
            oi=False,
        )
        if records:
            print(f"Success! Got {len(records)} candles.")
            print(f"Latest candle: {records[-1]}")
            print(f"Previous candle: {records[-2]}")
        else:
            print("Fetch succeeded but returned no data.")
    except Exception as e:
        print(f"Fetch failed: {e}")
