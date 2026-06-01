"""
Step 4 — lot sizing, transaction costs, and slippage.

Two P&L figures, deliberately separated:

  * GROSS = pnl_points * lot_size. This is EXACTLY what the live pipeline records
    (multiday_tracker.py: profit = round(pnl_points * lot_size, 2)) — no costs, no
    slippage. The headline -Rs607,939 over the 117 trades is therefore a GROSS number.
    Step 5 calibration must reproduce THIS.

  * NET  = GROSS - round-trip transaction costs - slippage. This is the honest
    economic result and the whole reason the backtester exists. Because GROSS is
    already deeply negative, costs can only make the verdict worse.

COST RATES are Zerodha / NSE equity-futures, intraday+overnight, as understood in
2026. They are ASSUMPTIONS — rates change; treat CostModel fields as the knobs and
re-verify before quoting net figures as precise. Costs run a few hundred rupees per
round trip on a ~Rs5-6 lakh notional, i.e. small next to the ~Rs5,196 avg loss/trade,
so rough is fine for the edge verdict — but they always push net below gross.

Lot size source: the live lot map comes from Kite NFO instruments (needs auth). For
offline/deterministic backtests we resolve in order: JSON cache -> the realized
multiday_trade_results.csv (authoritative for the 117-trade universe, same values
live used) -> live Kite map -> default 1 (warned).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, asdict
from pathlib import Path

import pandas as pd

LOGGER = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent / "cache"
_LOT_CACHE_PATH = CACHE_DIR / "lot_sizes.json"
_MULTIDAY_CSV = Path(__file__).resolve().parent.parent / "multiday_trade_results.csv"

_LOT_MAP: dict[str, int] | None = None


# -----------------------------------------------------------------------
# LOT SIZE
# -----------------------------------------------------------------------

def _load_lot_cache() -> dict[str, int]:
    if _LOT_CACHE_PATH.exists():
        try:
            return {k.upper(): int(v) for k, v in json.loads(_LOT_CACHE_PATH.read_text()).items()}
        except Exception as exc:
            LOGGER.warning("lot cache read failed: %s", exc)
    return {}


def _lot_map_from_multiday_csv() -> dict[str, int]:
    if not _MULTIDAY_CSV.exists():
        return {}
    df = pd.read_csv(_MULTIDAY_CSV, usecols=["symbol", "lot_size"])
    df = df.dropna(subset=["symbol", "lot_size"])
    return {str(s).strip().upper(): int(l) for s, l in zip(df["symbol"], df["lot_size"])}


def _save_lot_cache(lot_map: dict[str, int]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _LOT_CACHE_PATH.write_text(json.dumps(lot_map, indent=2, sort_keys=True))
    except Exception as exc:
        LOGGER.warning("lot cache write failed: %s", exc)


def _get_lot_map(refresh: bool = False) -> dict[str, int]:
    """Resolve and cache the symbol->lot_size map (JSON -> CSV -> live Kite)."""
    global _LOT_MAP
    if _LOT_MAP is not None and not refresh:
        return _LOT_MAP

    lot_map = {} if refresh else _load_lot_cache()
    if not lot_map:
        lot_map = _lot_map_from_multiday_csv()
        if not lot_map:
            try:   # last resort — live Kite (auth required)
                from multiday_tracker import _get_lot_size_map
                lot_map = {k.upper(): int(v) for k, v in _get_lot_size_map().items()}
            except Exception as exc:
                LOGGER.warning("live lot map fetch failed: %s", exc)
                lot_map = {}
        if lot_map:
            _save_lot_cache(lot_map)

    _LOT_MAP = lot_map
    return lot_map


def get_lot_size(symbol: str, refresh: bool = False) -> int:
    lot = _get_lot_map(refresh=refresh).get(symbol.strip().upper())
    if lot is None:
        LOGGER.warning("%s: lot size unknown -> defaulting to 1", symbol)
        return 1
    return int(lot)


# -----------------------------------------------------------------------
# COST MODEL  (Zerodha / NSE equity futures — 2026 assumptions)
# -----------------------------------------------------------------------

@dataclass(frozen=True)
class CostModel:
    brokerage_per_order: float = 20.0     # Rs20 or pct, whichever lower, PER leg
    brokerage_pct: float = 0.0003         # 0.03% of leg turnover
    stt_pct_sell: float = 0.0002          # 0.02% on SELL-side turnover (futures)
    exch_txn_pct: float = 0.0000190       # 0.0019% NSE futures, both legs
    sebi_pct: float = 0.000001            # Rs10/crore = 0.0001%, both legs
    gst_pct: float = 0.18                 # 18% on (brokerage + exch + sebi)
    stamp_pct_buy: float = 0.00002        # 0.002% on BUY-side turnover
    slippage_pct_per_side: float = 0.0    # adverse fill, each leg (knob; default off)


DEFAULT_COSTS = CostModel()


def round_trip_costs(
    entry_price: float,
    exit_price: float,
    lot_size: int,
    signal: str,
    model: CostModel = DEFAULT_COSTS,
) -> dict:
    """
    All-in round-trip cost (entry + exit legs) in rupees for one futures position.

    A BUY trade buys at entry and sells at exit; a SELL trade sells at entry and
    buys back at exit. STT hits the sell leg, stamp duty the buy leg.
    """
    qty = int(lot_size)
    if signal.strip().upper() == "BUY":
        buy_price, sell_price = entry_price, exit_price
    else:
        buy_price, sell_price = exit_price, entry_price

    buy_val = buy_price * qty
    sell_val = sell_price * qty

    brokerage = (min(model.brokerage_per_order, model.brokerage_pct * buy_val)
                 + min(model.brokerage_per_order, model.brokerage_pct * sell_val))
    stt = model.stt_pct_sell * sell_val
    exch = model.exch_txn_pct * (buy_val + sell_val)
    sebi = model.sebi_pct * (buy_val + sell_val)
    gst = model.gst_pct * (brokerage + exch + sebi)
    stamp = model.stamp_pct_buy * buy_val
    txn = brokerage + stt + exch + sebi + gst + stamp
    slippage = model.slippage_pct_per_side * (buy_val + sell_val)

    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exch_txn": round(exch, 2),
        "sebi": round(sebi, 2),
        "gst": round(gst, 2),
        "stamp": round(stamp, 2),
        "slippage": round(slippage, 2),
        "total_costs": round(txn + slippage, 2),
    }


def pnl_breakdown(
    pnl_points: float,
    entry_price: float,
    exit_price: float,
    lot_size: int,
    signal: str,
    model: CostModel = DEFAULT_COSTS,
) -> dict:
    """gross (points*lot, live-matching), cost components, and net (gross - costs)."""
    gross = round(pnl_points * lot_size, 2)
    costs = round_trip_costs(entry_price, exit_price, lot_size, signal, model)
    net = round(gross - costs["total_costs"], 2)
    return {
        "lot_size": int(lot_size),
        "pnl_points": round(pnl_points, 2),
        "gross_profit": gross,
        "costs": costs,
        "net_profit": net,
    }
