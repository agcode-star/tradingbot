from fetch_data import fetch_historical_data

print("Testing 75-Minute Data Fetch...")

try:
    df = fetch_historical_data(
        symbol="ICICIBANK",
        interval="75minute",
        days=10
    )

    print(df.tail())
    print(f"\nRows fetched: {len(df)}")

except Exception as e:
    print("ERROR:")
    print(str(e))