from fetch_data import fetch_historical_data
from indicators import apply_all_indicators


def test_indicators():
    print("Testing Indicators Module...")
    print("-" * 60)

    try:
        # Fetch Daily Data
        print("Fetching Daily Data for ICICIBANK...\n")

        df = fetch_historical_data(
            symbol="ICICIBANK",
            interval="day",
            days=120
        )

        if df.empty:
            print("No data fetched from fetch_data.py")
            return

        print(f"Rows fetched: {len(df)}")

        # Apply Indicators
        print("\nApplying Indicators...\n")

        final_df = apply_all_indicators(df)

        if final_df.empty:
            print("Indicators returned empty dataframe")
            return

        # Columns to review
        columns_to_check = [
            "date",
            "close",
            "volume",
            "rsi",
            "ema",
            "avg_volume",
            "volume_breakout",
            "tenkan_sen",
            "kijun_sen",
            "senkou_span_a",
            "senkou_span_b",
            "chikou_reference",
            "chikou_bullish",
            "chikou_bearish",
        ]

        available_columns = [
            col for col in columns_to_check
            if col in final_df.columns
        ]

        print("Latest 10 Rows with Indicators:\n")

        print(
            final_df[available_columns]
            .tail(10)
            .to_string(index=False)
        )

        print("\n" + "-" * 60)
        print("Latest Candle Summary")
        print("-" * 60)

        latest = final_df.iloc[-1]

        print(f"Date                : {latest['date']}")
        print(f"Close Price         : {round(latest['close'], 2)}")
        print(f"RSI                 : {round(latest['rsi'], 2)}")
        print(f"EMA 20              : {round(latest['ema'], 2)}")
        print(f"Average Volume      : {round(latest['avg_volume'], 2)}")
        print(f"Volume Breakout     : {latest['volume_breakout']}")

        print(f"Tenkan Sen          : {round(latest['tenkan_sen'], 2)}")
        print(f"Kijun Sen           : {round(latest['kijun_sen'], 2)}")
        print(f"Senkou Span A       : {round(latest['senkou_span_a'], 2)}")
        print(f"Senkou Span B       : {round(latest['senkou_span_b'], 2)}")

        print(f"Chikou Reference    : {round(latest['chikou_reference'], 2)}")
        print(f"Chikou Bullish      : {latest['chikou_bullish']}")
        print(f"Chikou Bearish      : {latest['chikou_bearish']}")

        print("\nInterpretation:")

        if latest["close"] > max(
            latest["senkou_span_a"],
            latest["senkou_span_b"]
        ):
            print("→ Price is ABOVE cloud (Bullish)")

        elif latest["close"] < min(
            latest["senkou_span_a"],
            latest["senkou_span_b"]
        ):
            print("→ Price is BELOW cloud (Bearish)")

        else:
            print("→ Price is INSIDE cloud (Neutral)")

        if latest["tenkan_sen"] > latest["kijun_sen"]:
            print("→ Tenkan > Kijun (Bullish Momentum)")
        else:
            print("→ Tenkan < Kijun (Weak Momentum)")

        if latest["chikou_bullish"]:
            print("→ Chikou confirms bullish structure")
        elif latest["chikou_bearish"]:
            print("→ Chikou confirms bearish structure")
        else:
            print("→ Chikou neutral")

        print("\nIndicators Test Completed Successfully")

    except Exception as e:
        print("\nERROR OCCURRED")
        print(str(e))


if __name__ == "__main__":
    test_indicators()

