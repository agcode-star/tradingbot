# Strategy Improvement Log

Analysis based on EOD + multiday trade results (May 6 – May 22, 2026).

---

## Implementation Status

| ID | Description | Status | File(s) Changed |
|---|---|---|---|
| A1 | Ichimoku 5-level bias gate | Implemented | `utils/market_bias.py`, `morning_execution.py` |
| A2 | Opening gap override (±0.75% / ±1.5%) | Implemented | `utils/market_bias.py` |
| A3 | Stock-to-parent-index mapping | Implemented | `utils/market_bias.py` |
| A4 | PCR tiebreaker for NIFTY NEUTRAL | Implemented | `utils/market_bias.py` |
| B1 | Rupee risk cap ₹15k/trade | Skipped | — |
| B2 | 3-day SL cooldown after SL hit | Skipped | — |
| B3 | Hard cap 5 trades/day | Skipped | — |
| C1 | Time-stop on first 75-min candle | Implemented | `multiday_tracker.py` |
| C2 | Multiday reversal detection | Implemented | `multiday_tracker.py` |
| C3 | Trailing SL to breakeven at 50% T1 | Implemented | `multiday_tracker.py` |
| — | Tighten MAX_RISK_PCT 5% → 2.5% | Skipped | — |

**Why B1/B2/B3 and MAX_RISK_PCT were skipped:** User decided to implement A1–A4 (pre-execution bias filtering) and C1–C3 (exit management) first, as these address the two largest loss sources. B items are deferred for a future review after live results from A/C improvements are available.

---

## Group A — Market Bias Gate

**Problem:** Strategy scans individual stock setups but ignores broad market direction. On days like May 14 (Nifty UP +0.54%, bot had 12 SELL signals → -₹80,296) and May 22 (Nifty UP +0.42%, 7 SELL signals → -₹33,100), macro flow overrides individual setups completely.

**Design decision:** Bias is checked at **execution time** (9:30 AM in `morning_execution.py`), not at scan time. This ensures the actual opening gap and first-candle direction are used — not stale EOD data from 15 hours earlier.

---

### A1 — Ichimoku 5-Level Bias Classification

**File:** `utils/market_bias.py` → `_classify_bias()`

**Logic (split-candle approach):**
- `iloc[-2]` = yesterday's last complete 75-min candle → Tenkan/Kijun cross, Chikou (stable values)
- `iloc[-1]` = today's partial candle (9:15 open at 9:30 AM) → current price vs cloud

| Bias | Condition | Effect |
|---|---|---|
| STRONG_BULLISH | Above cloud + TK bullish + Chikou bullish | Block ALL SELL signals |
| BULLISH | Above cloud + TK bullish | Block Grade-B SELL (Grade A allowed) |
| NEUTRAL | Mixed / inside cloud | No filtering |
| BEARISH | Below cloud + TK bearish | Block Grade-B BUY (Grade A allowed) |
| STRONG_BEARISH | Below cloud + TK bearish + Chikou bearish | Block ALL BUY signals |

**Estimated impact:** ~+₹113,000 over 3 weeks (avoids May 14 and May 22 disasters).

---

### A2 — Opening Gap Override

**File:** `utils/market_bias.py` → `_apply_gap_override()`

**Logic:** Gap = `(today's open − yesterday's close) / yesterday's close`

| Gap magnitude | Shift |
|---|---|
| > +1.5% (strong gap up) | Bias +2 levels (e.g. NEUTRAL → STRONG_BULLISH) |
| +0.75% to +1.5% (moderate gap up) | Bias +1 level |
| −0.75% to +0.75% | No change |
| −0.75% to −1.5% (moderate gap down) | Bias −1 level |
| < −1.5% (strong gap down) | Bias −2 levels |

Gaps this small (-0.207% on May 26) do not shift the bias — only significant overnight moves do.

---

### A3 — Stock-to-Parent-Index Mapping

**File:** `utils/market_bias.py` → `STOCK_INDEX_MAP`

Each stock is routed to its parent index for bias lookup. Stocks not in the map default to NIFTY.

| Index | Stocks |
|---|---|
| BANKNIFTY | HDFCBANK, ICICIBANK, AXISBANK, SBIN, KOTAKBANK, INDUSINDBK, IDFCFIRSTB, PNB, BANKBARODA, FEDERALBNK, AUBANK |
| FINNIFTY | JIOFIN, CHOLAFIN |
| NIFTYNXT50 | NMDC, ETERNAL, AMBUJACEM, RECLTD, TATAPOWER, PFC, VBL, DLF, ADANIGREEN, ADANIENSOL, TVSMOTOR, INDIGO, BSE, TRENT, HAL |
| MIDCPNIFTY | CANBK, ASHOKLEY, SAIL, UNIONBANK, BHEL, INDUSTOWER, GLENMARK, DIXON |
| NIFTY | All remaining stocks |

---

### A4 — PCR Tiebreaker for NIFTY NEUTRAL

**File:** `utils/market_bias.py` → `_pcr_trend()`, `_get_nifty_pcr()`

Only activates when NIFTY Ichimoku classifies as NEUTRAL (mixed/inside-cloud). PCR is computed from ATM ± 10 strikes on the near-month expiry.

| PCR condition | Shift |
|---|---|
| PCR > 1.2 and rising 3 days | NEUTRAL → BEARISH |
| PCR < 0.8 and falling 3 days | NEUTRAL → BULLISH |
| Otherwise | NEUTRAL unchanged |

PCR history stored in `logs/pcr_history.json` (rolling 5-day window).

---

## Group B — Risk Filters (Deferred)

### B1 — Rupee Risk Cap ₹15,000/Trade

**Problem:** Current 5% filter in `scanner.py` ignores lot size. POWERINDIA May 14: 1,589 pts × 25 lot = ₹39,725 risk. One SL hit wipes 3–4 normal wins.

**Proposed fix:**
```python
# strategy_config.py
MAX_RUPEE_RISK_PER_TRADE = 15_000

# scanner.py — replace current risk_pct block
risk_rupees = levels["risk"] * lot_size
if risk_rupees <= MAX_RUPEE_RISK_PER_TRADE:
    trade_levels = levels
```

**Estimated impact:** ~+₹65,000 over 3 weeks. **Status: Deferred.**

---

### B2 — 3-Day Cooldown After SL Hit

**Problem:** Same stocks re-entered 1–2 days after SL hit in the same direction.

| Stock | First entry | Re-entry | Combined loss |
|---|---|---|---|
| GLENMARK | May 20 BUY SL -₹28,743 | May 21 BUY SL -₹15,037 | -₹43,780 |
| WIPRO | May 13 SELL SL -₹19,440 | May 14 SELL SL -₹19,050 | -₹38,490 |

**Proposed fix:** Persist a cooldown dict `{symbol: last_sl_date}` between scanner runs. Skip symbol if SL hit within 3 business days.

**Estimated impact:** ~+₹40,000 over 3 weeks. **Status: Deferred.**

---

### B3 — Hard Cap: 5 Trades Per Day

**Problem:** `TOP_BUY_ALERT_COUNT = 5` and `TOP_SELL_ALERT_COUNT = 5` exist in `strategy_config.py` but are advisory only. May 14 had 13 trades at ~23% win rate.

**Proposed fix:**
```python
# scanner.py — after _partition_results()
buy  = _sort_results(buy_raw)[:5]   # Grade A first → Fresh Breakout → Chikou confirmed
sell = _sort_results(sell_raw)[:5]
```

**Estimated impact:** ~+₹25,000 over 3 weeks. **Status: Deferred.**

---

## Group C — Exit Management

**Problem:** No early exit mechanism for "setup failed" scenarios. Only hard SL, T1, or 5-day force exit existed. Several trades reversed intraday or over multiple days but stayed open until full SL hit.

All C improvements run in `multiday_tracker.py` which is executed **after market close** (3:45 PM+). Full day candle history is available from Kite at that point.

---

### C1 — Time-Stop on First Complete 75-Min Candle

**File:** `multiday_tracker.py` → `_check_time_stop()`

**Condition:** Only runs on day 0 (same day as entry, first tracker run).

**Logic:** Takes the first 5 × 15-min candles after execution time = first complete 75-min block after entry.

- BUY trade: if block closes **below its open AND below entry price** → exit at block close
- SELL trade: if block closes **above its open AND above entry price** → exit at block close

**Why:** If the first 75-min candle after entry moves against the signal, the setup has failed. May 20 example — gap down open led to SELL entries, but market reversed by 10:30 AM; SL was hit later at much worse prices.

**Exit status logged:** `TIME_STOP`

---

### C2 — Multiday Reversal Detection

**File:** `multiday_tracker.py` → `_check_reversal()`

**Condition:** Runs after the candle walk when no SL/T1 was hit AND days_held ≥ 1.

**Logic (3-layer check on completed 75-min candle `iloc[-2]`):**

For a **SELL** trade (detecting bullish reversal):
- Layer 1: `close > cloud_bottom` — price re-entered the cloud
- Layers 2+3: `Tenkan > Kijun AND RSI > 50` — momentum confirmed bullish

For a **BUY** trade (detecting bearish reversal):
- Layer 1: `close < cloud_top` — price fell back into the cloud
- Layers 2+3: `Tenkan < Kijun AND RSI < 50` — momentum confirmed bearish

Either Layer 1 OR (Layer 2 + Layer 3) is sufficient to trigger exit.

**Exit status logged:** `REVERSAL` at last close price.

---

### C3 — Trailing SL to Breakeven at 50% of T1

**File:** `multiday_tracker.py` → inside candle walk loop

**Logic (applied to every candle walked, new or held trades):**

```python
# BUY
halfway = entry + 0.5 * (t1 - entry)
if running_high >= halfway:
    sl = max(sl, entry)   # trail SL up to entry (breakeven)

# SELL
halfway = entry - 0.5 * (entry - t1)
if running_low <= halfway:
    sl = min(sl, entry)   # trail SL down to entry (breakeven)
```

**Persistence:** The updated `sl` is saved to `multiday_trade_results.csv` column `sl` after each run. `original_sl` column preserves the original SL for auditing. Next day's run loads the breakeven SL automatically.

**Example:** ASIANPAINT May 7 — entry 2,539, T1 2,694, intraday high 2,669 (96% of T1 distance). With C3, SL would have moved to 2,539 (entry). Eventual multiday exit was a loss; with C3 it would be zero instead.

**Estimated impact:** ~+₹20,000 over 3 weeks. **Exit status:** Still logs as `SL_HIT` (at entry price = zero P&L).

---

## Estimated Total Recovery (3-week backtest)

| Group | ID | Fix | Est. recovery | Status |
|---|---|---|---|---|
| A | A1–A4 | Market bias gate at execution | ~+₹113,000 | Implemented |
| B | B1 | Rupee risk cap ₹15k/trade | ~+₹65,000 | Deferred |
| B | B2 | 3-day SL cooldown | ~+₹40,000 | Deferred |
| B | B3 | 5 trades/day hard cap | ~+₹25,000 | Deferred |
| C | C3 | Trailing SL to breakeven | ~+₹20,000 | Implemented |

Items A and C require no changes to the signal engine — they are filters and exit rules applied after signal generation.
