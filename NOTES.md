# Trading Bot — Project Notes

## Overview

Automated F&O day-trading bot for Indian stock markets using the Zerodha Kite API.
Combines multi-timeframe analysis (Daily + 75-min) with a score-based signal system
to generate intraday/swing signals on 80+ NSE stocks.

---

## Architecture & Data Flow

```
Evening / Pre-Market:
  Scanner → 80 stocks → Indicators → Signal Score → Trade Levels → trade_log.csv (OPEN)

Morning (9:20 AM):
  Morning Execution → Load OPEN trades → Validate vs market open price
      ├── ENTER     (price within ±0.5% of entry)
      ├── SKIP      (gap > 2%, RR < 1.5, already near target/SL)
      └── WAIT      → Poll every 60s → Breakout trigger → TRIGGERED

End of Day:
  update_trade_results() → WIN (reached T1) / LOSS (hit SL)
```

---

## Signal Strategy (Score-Based)

| Condition                        | Points |
|----------------------------------|--------|
| RSI < 50 (BUY bias)              | 1.0    |
| Close > EMA(20)                  | 1.0    |
| Price above Ichimoku Cloud       | 1.0    |
| Tenkan > Kijun                   | 1.0    |
| RSI Rising                       | 1.0    |
| Chikou confirmation              | +0.5   |
| Volume breakout (> 1.5x avg)     | +0.5   |

- **A-Grade** (>= 4.5) → Execute trade
- **B-Grade** (3.0 – 4.4) → WAIT for breakout
- **< 3.0** → Avoid

**Trade Levels:**
- Entry = Latest High + 0.1% buffer
- SL = max(3-candle low, Kijun-sen), capped at 5% max risk
- T1 = Entry + 2x risk (RR 1:2)
- T2 = Entry + 3x risk (RR 1:3)

---

## Key Files

| File | Purpose |
|------|---------|
| strategy.py | Signal generator (score-based, 937 lines) |
| indicators.py | RSI, EMA, Ichimoku, Volume calculations |
| scanner.py | 80-stock universe scan orchestrator |
| morning_execution.py | Trade validation & WAIT monitoring at market open |
| fetch_data.py | Kite API data fetch with retry/chunking |
| kite_login.py | Authentication with token caching & auto-refresh |
| trade_logger.py | CSV-based trade log management |
| trade_levels.py | Entry / SL / Target calculation |
| signal_tracker.py | Signal history persistence (30-day retention) |
| performance_analyzer.py | Win rate, RR, expectancy metrics |
| entry_validator.py | Morning open price validation |
| strategy_config.py | Strategy thresholds and parameters |
| config.py | Market hours configuration |

---

## Ichimoku Design Decisions

- **Ichimoku is applied on 75-min candles** — not the daily chart. This is intentional.
  Chikou comparing current 75-min close vs close[26 × 75-min] is correct for this timeframe.

- **Senkou Span A & B have NO forward shift** — intentional design decision. The scanner
  compares current price against the cloud boundary computed from current Tenkan/Kijun.
  Adding shift(26) would require 78 bars for Senkou B (vs 52) and would compare price
  against 5-day-old cloud values — too stale for an intraday F&O scanner.

---

## Known Issues

| # | Issue | Priority |
|---|-------|----------|
| 1 | Race condition in CSV trade logger — concurrent scans can corrupt/lose trades | High |
| 2 | 75-min candle grouping in fetch_data.py groups every 5×15min candles regardless of time gaps — a gap candle merges with the next session | Medium |
| 3 | No signal history cleanup job — 30-day retention policy is defined but never enforced | Medium |
| 4 | Hard-coded 80-stock universe inside scanner.py — requires code changes to add/remove stocks | Low |
| 5 | No lot size / position sizing — all trades treated as 1 unit; F&O has specific lot sizes | Medium |
| 6 | No test framework — manual print-based tests, no mocking, depends on live Kite API | Low |
| 7 | schedule package in requirements.txt is imported but unused | Low |

---

## Proposed Improvements

### Strategy Enhancements

| # | Proposal | Benefit |
|---|-----------|---------|
| 1 | ATR-based SL instead of fixed 3-candle low | More adaptive to volatility |
| 2 | Partial exit at T1, trail SL to breakeven | Locks profits, reduces loss rate |
| 3 | ADX filter (trend strength > 20) | Filters ranging markets, likely improves win rate |
| 4 | Time-of-day filter | Avoid first 15 min and last 30 min noise |
| 5 | Lot size / position sizing per F&O contract | Accurate P&L tracking |

### Infrastructure

| # | Proposal | Benefit |
|---|-----------|---------|
| 6 | SQLite for trade log + signal history | Atomic writes, no race conditions, queryable |
| 7 | pytest + mocking for tests | Testable without live Kite access |
| 8 | Structured logging (Python logging config) | Centralized logs with levels and rotation |
| 9 | Signal history cleanup job | Enforce 30-day retention automatically |
| 10 | Externalize stock universe to CSV/JSON | Add/remove stocks without code changes |
| 11 | Scheduled runner (Windows Task Scheduler) | Automate scanner at EOD, execution at 9:20 AM |
| 12 | Backtesting module | Validate strategy on historical data before live trading |

### Nice-to-Have

| # | Proposal |
|---|-----------|
| 13 | Sector/index filter — only scan stocks above their sector index EMA |
| 14 | Options chain integration — check Put-Call ratio before F&O entries |
| 15 | Dashboard (Streamlit) for trade log visualization |
| 16 | Auto position squareoff if T2 not hit by 3:00 PM |

---

## Performance (as of 2026-05-05)

- Win rate: ~42% (11W : 15L since 2026-04-27)
- Active trades: 9 ENTERED (BAJFINANCE BUY, BHARTIARTL SELL, CIPLA BUY, DRREDDY SELL + 5 more)

---

## Change Log

| Date | Change | File |
|------|--------|------|
| 2026-05-05 | Reverted Senkou shift — no-shift is correct for scanner use (stale cloud issue) | indicators.py |
| 2026-05-05 | Fixed index mismatch in `validate_and_act` — switched to mask-based status updates | morning_execution.py |
| 2026-05-05 | WAIT trades now marked SKIPPED on timeout/EOD via `_finalize_wait_trades` | morning_execution.py |
| 2026-05-05 | Removed dead `idx` field from `wait_trades` dict | morning_execution.py |
