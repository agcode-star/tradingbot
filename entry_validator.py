import pandas as pd


class EntryValidationResult:
    ENTER = "ENTER"
    SKIP = "SKIP"
    WAIT = "WAIT"


def validate_entry(
    signal: str,
    entry: float,
    sl: float,
    t1: float,
    open_price: float,
    latest_high=None,
    latest_low=None,
    config: dict = None
) -> dict:
    """
    Validate whether to ENTER / WAIT / SKIP a trade
    based on market open conditions.
    """

    # -----------------------------------
    # DEFAULT CONFIG
    # -----------------------------------

    cfg = {
        "entry_tolerance_pct": 0.005,   # ±0.5%
        "max_gap_pct": 0.02,            # 2%
        "min_rr_required": 1.5,
        "near_target_threshold": 0.8,
        "near_sl_threshold": 0.3
    }

    if config:
        cfg.update(config)

    # -----------------------------------
    # BASIC VALIDATION
    # -----------------------------------

    values = [entry, sl, t1, open_price]

    if any(pd.isna(x) for x in values):
        return _result("SKIP", "Invalid input data")

    # -----------------------------------
    # GAP CALCULATION
    # -----------------------------------

    gap_pct = (open_price - entry) / entry

    if abs(gap_pct) > cfg["max_gap_pct"]:
        return _result("SKIP", f"Gap too large ({round(gap_pct*100,2)}%)")

    # -----------------------------------
    # RR CALCULATION (UPDATED AT OPEN)
    # -----------------------------------

    if signal == "BUY":
        risk = open_price - sl
        reward = t1 - open_price
    else:
        risk = sl - open_price
        reward = open_price - t1

    if risk <= 0:
        return _result("SKIP", "Invalid risk")

    rr = reward / risk

    if rr < cfg["min_rr_required"]:
        return _result("SKIP", f"Low RR ({round(rr,2)})")

    # -----------------------------------
    # NEAR TARGET CHECK
    # -----------------------------------

    total_range = abs(t1 - entry)
    if total_range > 0:
        progress = abs(open_price - entry) / total_range

        if progress >= cfg["near_target_threshold"]:
            return _result("SKIP", "Already near target")

    # -----------------------------------
    # NEAR SL CHECK
    # -----------------------------------

    risk_range = abs(entry - sl)
    if risk_range > 0:
        sl_distance = abs(open_price - sl) / risk_range

        if sl_distance <= cfg["near_sl_threshold"]:
            return _result("SKIP", "Too close to SL")

    # -----------------------------------
    # ENTRY ZONE CHECK
    # -----------------------------------

    entry_diff_pct = abs(open_price - entry) / entry

    if entry_diff_pct <= cfg["entry_tolerance_pct"]:
        return _result("ENTER", "Perfect entry")

    # -----------------------------------
    # OTHERWISE WAIT
    # -----------------------------------

    return _result("WAIT", "Wait for better price")


def _result(action: str, reason: str) -> dict:
    return {
        "action": action,
        "reason": reason
    }

