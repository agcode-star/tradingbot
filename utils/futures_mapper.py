# utils/futures_mapper.py

import pandas as pd

_NFO_INSTRUMENTS_CACHE: list | None = None


def get_active_future_symbol(symbol, kite):
    global _NFO_INSTRUMENTS_CACHE
    if _NFO_INSTRUMENTS_CACHE is None:
        _NFO_INSTRUMENTS_CACHE = kite.instruments("NFO")
    instruments = _NFO_INSTRUMENTS_CACHE

    futures = [
        i for i in instruments
        if i["name"] == symbol and i["segment"] == "NFO-FUT"
    ]

    if not futures:
        return None

    futures = sorted(futures, key=lambda x: x["expiry"])
    current = futures[0]

    today = pd.Timestamp.today().normalize()
    expiry = pd.Timestamp(current["expiry"]).normalize()

    days_to_expiry = len(pd.bdate_range(today, expiry)) - 1

    if days_to_expiry <= 3 and len(futures) > 1:
        return futures[1]["tradingsymbol"]

    return current["tradingsymbol"]