"""
Backtest harness (work in progress).

Step 2: point-in-time slice -> signal -> levels for a single symbol/day,
built strictly on top of the live modules (indicators, strategy, trade_levels)
so the backtest exercises the SAME code path as production.
"""
