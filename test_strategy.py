from fetch_data import fetch_historical_data
from indicators import apply_all_indicators
from strategy import generate_trade_signal


def test_strategy():
    print("Testing Strategy Module...")
    print("=" * 70)

    try:
        # -----------------------------
        # DAILY DATA
        # -----------------------------
        print("Fetching DAILY data for ICICIBANK...\n")

        df_daily_raw = fetch_historical_data(
            symbol="ICICIBANK",
            interval="day",
            days=120
        )

        if df_daily_raw.empty:
            print("No Daily data fetched.")
            return

        df_daily = apply_all_indicators(df_daily_raw)

        print(f"Daily rows fetched: {len(df_daily)}")

        # -----------------------------
        # 75-MIN DATA
        # -----------------------------
        print("\nFetching 75-minute data for ICICIBANK...\n")

        df_75_raw = fetch_historical_data(
            symbol="ICICIBANK",
            interval="75minute",
            days=20
        )

        if df_75_raw.empty:
            print("No 75-minute data fetched.")
            return

        df_75 = apply_all_indicators(df_75_raw)

        print(f"75-minute rows fetched: {len(df_75)}")

        # -----------------------------
        # GENERATE SIGNAL
        # -----------------------------
        print("\nGenerating Trade Signal...\n")

        result = generate_trade_signal(
            df_daily=df_daily,
            df_75min=df_75
        )

        print("=" * 70)
        print("FINAL TRADE DECISION")
        print("=" * 70)

        print(f"Signal       : {result['signal']}")
        print(f"Setup Grade  : {result['setup_grade']}")
        print(f"Reason       : {result['reason']}")

        # -----------------------------
        # LATEST DAILY SNAPSHOT
        # -----------------------------
        print("\n" + "=" * 70)
        print("LATEST DAILY SNAPSHOT")
        print("=" * 70)

        latest_daily = df_daily.iloc[-1]

        print(f"Date                : {latest_daily['date']}")
        print(f"Close Price         : {round(latest_daily['close'], 2)}")
        print(f"RSI                 : {round(latest_daily['rsi'], 2)}")
        print(f"EMA 20              : {round(latest_daily['ema'], 2)}")
        print(f"Volume Breakout     : {latest_daily['volume_breakout']}")

        # -----------------------------
        # LATEST 75-MIN SNAPSHOT
        # -----------------------------
        print("\n" + "=" * 70)
        print("LATEST 75-MIN SNAPSHOT")
        print("=" * 70)

        latest_75 = df_75.iloc[-1]
        previous_75 = df_75.iloc[-2]

        print(f"Date                : {latest_75['date']}")
        print(f"Close Price         : {round(latest_75['close'], 2)}")
        print(f"RSI                 : {round(latest_75['rsi'], 2)}")
        print(f"Previous RSI        : {round(previous_75['rsi'], 2)}")

        print(f"Tenkan Sen          : {round(latest_75['tenkan_sen'], 2)}")
        print(f"Kijun Sen           : {round(latest_75['kijun_sen'], 2)}")
        print(f"Senkou Span A       : {round(latest_75['senkou_span_a'], 2)}")
        print(f"Senkou Span B       : {round(latest_75['senkou_span_b'], 2)}")

        print(f"Chikou Bullish      : {latest_75['chikou_bullish']}")
        print(f"Chikou Bearish      : {latest_75['chikou_bearish']}")

        print("\n" + "=" * 70)
        print("QUICK INTERPRETATION")
        print("=" * 70)

        if latest_75["close"] > max(
            latest_75["senkou_span_a"],
            latest_75["senkou_span_b"]
        ):
            print("→ Price ABOVE cloud (Bullish)")

        elif latest_75["close"] < min(
            latest_75["senkou_span_a"],
            latest_75["senkou_span_b"]
        ):
            print("→ Price BELOW cloud (Bearish)")

        else:
            print("→ Price INSIDE cloud (Neutral)")

        if latest_75["tenkan_sen"] > latest_75["kijun_sen"]:
            print("→ Tenkan > Kijun (Bullish Momentum)")
        else:
            print("→ Tenkan < Kijun (Weak Momentum)")

        if latest_75["rsi"] > previous_75["rsi"]:
            print("→ RSI Rising")
        else:
            print("→ RSI Falling")

        print("\nStrategy Test Completed Successfully")

    except Exception as e:
        print("\nERROR OCCURRED")
        print(str(e))


if __name__ == "__main__":
    test_strategy()
