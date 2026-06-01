import logging
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import Iterable, Optional

import pandas as pd
from kiteconnect.exceptions import KiteException

from kite_login import KiteLoginError, get_authenticated_client
from utils.futures_mapper import get_active_future_symbol


LOGGER = logging.getLogger(__name__)

NSE_EXCHANGE = "NSE"
BASE_COLUMNS = ["date", "open", "high", "low", "close", "volume"]

SUPPORTED_INTERVALS = {"day", "15minute", "60minute", "75minute"}

DIRECT_INTERVAL_MAP = {
    "day": "day",
    "15minute": "15minute",
    "60minute": "60minute",
}

INTRADAY_FETCH_INTERVAL = "15minute"

INSTRUMENT_CACHE: dict[str, int] = {}

MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2

INTRADAY_CHUNK_DAYS = 50
DAILY_CHUNK_DAYS = 365

MARKET_OPEN_TIME = dt_time(hour=9, minute=15)


class FetchDataError(Exception):
    """Raised when historical data retrieval fails."""


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()

    if not normalized:
        raise FetchDataError("Symbol cannot be empty.")

    return normalized


def _empty_dataframe() -> pd.DataFrame:
    return pd.DataFrame(columns=BASE_COLUMNS)


def _sleep_before_retry(attempt: int) -> None:
    delay = RETRY_BACKOFF_SECONDS ** attempt
    time.sleep(delay)


def _retryable_call(operation_name: str, func, *args, **kwargs):
    last_error: Optional[Exception] = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return func(*args, **kwargs)

        except (
            KiteLoginError,
            KiteException,
            ConnectionError,
            TimeoutError,
            OSError,
        ) as exc:
            last_error = exc

            LOGGER.warning(
                "%s failed on attempt %s/%s: %s",
                operation_name,
                attempt,
                MAX_RETRIES,
                exc,
            )

            if attempt < MAX_RETRIES:
                _sleep_before_retry(attempt)

    raise FetchDataError(
        f"{operation_name} failed after {MAX_RETRIES} attempts."
    ) from last_error


def _build_dataframe(records: list[dict]) -> pd.DataFrame:
    if not records:
        return _empty_dataframe()

    frame = pd.DataFrame.from_records(records)

    if frame.empty:
        return _empty_dataframe()

    frame = frame.loc[
        :,
        [column for column in BASE_COLUMNS if column in frame.columns]
    ].copy()

    frame["date"] = pd.to_datetime(
        frame["date"],
        errors="coerce"
    )

    frame = frame.dropna(subset=["date"])

    frame = (
        frame.sort_values("date")
        .drop_duplicates(subset=["date"], keep="last")
        .reset_index(drop=True)
    )

    return frame[BASE_COLUMNS]


def _date_range_chunks(
    start_dt: datetime,
    end_dt: datetime,
    chunk_days: int,
) -> Iterable[tuple[datetime, datetime]]:

    current_start = start_dt
    delta = timedelta(days=chunk_days)

    while current_start <= end_dt:
        current_end = min(current_start + delta, end_dt)

        yield current_start, current_end

        current_start = current_end + timedelta(seconds=1)


def _get_history_for_chunk(
    client,
    instrument_token: int,
    interval: str,
    chunk_start: datetime,
    chunk_end: datetime,
) -> list[dict]:

    return client.historical_data(
        instrument_token=instrument_token,
        from_date=chunk_start,
        to_date=chunk_end,
        interval=interval,
        continuous=False,
        oi=False,
    )


def _fetch_nse_instruments(client) -> list[dict]:
    return client.instruments(NSE_EXCHANGE)

def _fetch_nfo_instruments(client) -> list[dict]:
    return client.instruments("NFO")

def _fetch_history_in_chunks(
    client,
    instrument_token: int,
    interval: str,
    start_dt: datetime,
    end_dt: datetime,
    chunk_days: int,
) -> list[dict]:

    records: list[dict] = []

    for chunk_start, chunk_end in _date_range_chunks(
        start_dt,
        end_dt,
        chunk_days,
    ):
        LOGGER.info(
            "Fetching %s candles for token=%s from %s to %s",
            interval,
            instrument_token,
            chunk_start,
            chunk_end,
        )

        chunk_records = _retryable_call(
            f"historical_data[{interval}]",
            _get_history_for_chunk,
            client,
            instrument_token,
            interval,
            chunk_start,
            chunk_end,
        )

        records.extend(chunk_records or [])

    return records



def _resample_to_75_minutes(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Convert 15-minute candles into exact NSE-aligned
    75-minute candles:

    09:15
    10:30
    11:45
    13:00
    14:15
    15:30
    """

    if frame.empty:
        return frame

    df = frame.copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date")

    # Extract trading day
    df["trade_date"] = df["date"].dt.date

    final_frames = []

    for trade_day, group in df.groupby("trade_date"):
        group = group.sort_values("date").reset_index(drop=True)

        # Create bucket index manually
        group["bucket"] = group.index // 5

        aggregated = (
            group.groupby("bucket")
            .agg(
                {
                    "date": "first",
                    "open": "first",
                    "high": "max",
                    "low": "min",
                    "close": "last",
                    "volume": "sum",
                }
            )
            .reset_index(drop=True)
        )

        final_frames.append(aggregated)

    if not final_frames:
        return pd.DataFrame(columns=BASE_COLUMNS)

    result = pd.concat(final_frames, ignore_index=True)

    return result[BASE_COLUMNS]



def get_instrument_token(symbol: str) -> int:
    """
    Fetch and cache instrument token
    for NSE (cash) and NFO (futures).
    """

    normalized_symbol = _normalize_symbol(symbol)

    # -----------------------------------
    # CACHE CHECK
    # -----------------------------------
    cached_token = INSTRUMENT_CACHE.get(normalized_symbol)
    if cached_token is not None:
        return cached_token

    client = get_authenticated_client()

    # -----------------------------------
    # DETECT FUTURES OR CASH
    # -----------------------------------
    is_future = "FUT" in normalized_symbol

    if is_future:
        exchange = "NFO"
        fetch_fn = _fetch_nfo_instruments   # 🔥 NEW
    else:
        exchange = NSE_EXCHANGE
        fetch_fn = _fetch_nse_instruments

    # -----------------------------------
    # FETCH INSTRUMENTS
    # -----------------------------------
    instruments = _retryable_call(
        f"instruments[{exchange}]",
        fetch_fn,
        client,
    )

    # -----------------------------------
    # SEARCH TOKEN
    # -----------------------------------
    for instrument in instruments:
        if (
            instrument.get("tradingsymbol") == normalized_symbol
            and instrument.get("exchange") == exchange
        ):
            token = int(instrument["instrument_token"])

            INSTRUMENT_CACHE[normalized_symbol] = token
            return token

    # -----------------------------------
    # ERROR
    # -----------------------------------
    raise FetchDataError(
        f"Instrument token not found for symbol: {normalized_symbol} ({exchange})"
    )


def fetch_historical_data(
    symbol: str,
    interval: str,
    days: int = 100,
) -> pd.DataFrame:
    """
    Supported intervals:

    - day
    - 60minute
    - 75minute (built using 15-minute candles)
    """

    normalized_symbol = _normalize_symbol(symbol)
    normalized_interval = interval.strip().lower()

    if normalized_interval not in SUPPORTED_INTERVALS:
        raise FetchDataError(
            f"Unsupported interval: {interval}. "
            f"Use one of: {sorted(SUPPORTED_INTERVALS)}"
        )

    if days <= 0:
        raise FetchDataError(
            "days must be greater than 0"
        )

    client = get_authenticated_client()

    # 🔥 NEW: Resolve FUTURES symbol 
    fut_symbol = get_active_future_symbol(normalized_symbol, client) 
    
    #fallback safety 
    final_symbol = fut_symbol if fut_symbol else normalized_symbol 
    
    # 🔥 Use FUT symbol for token 
    instrument_token = get_instrument_token(final_symbol)

    # instrument_token = get_instrument_token(normalized_symbol)

    now = datetime.now()

    # DAILY DATA
    if normalized_interval == "day":
        start_dt = datetime.combine(
            date.today() - timedelta(days=days),
            MARKET_OPEN_TIME,
        )

        raw_records = _fetch_history_in_chunks(
            client=client,
            instrument_token=instrument_token,
            interval=DIRECT_INTERVAL_MAP["day"],
            start_dt=start_dt,
            end_dt=now,
            chunk_days=DAILY_CHUNK_DAYS,
        )

        return _build_dataframe(raw_records)

    # INTRADAY START DATE
    start_dt = now - timedelta(days=days)

    # 60-MINUTE DATA
    if normalized_interval == "60minute":
        raw_records = _fetch_history_in_chunks(
            client=client,
            instrument_token=instrument_token,
            interval=DIRECT_INTERVAL_MAP["60minute"],
            start_dt=start_dt,
            end_dt=now,
            chunk_days=INTRADAY_CHUNK_DAYS,
        )

        return _build_dataframe(raw_records)

    # 15-MINUTE DATA
    if normalized_interval == "15minute":
        raw_records = _fetch_history_in_chunks(
            client=client,
            instrument_token=instrument_token,
            interval=INTRADAY_FETCH_INTERVAL,
            start_dt=start_dt,
            end_dt=now,
            chunk_days=INTRADAY_CHUNK_DAYS,
        )
        return _build_dataframe(raw_records)

    # 75-MINUTE DATA
    raw_records = _fetch_history_in_chunks(
        client=client,
        instrument_token=instrument_token,
        interval=INTRADAY_FETCH_INTERVAL,
        start_dt=start_dt,
        end_dt=now,
        chunk_days=INTRADAY_CHUNK_DAYS,
    )

    base_frame = _build_dataframe(raw_records)

    return _resample_to_75_minutes(base_frame)


def test_fetch() -> pd.DataFrame:
    """
    Quick sanity test using ICICIBANK
    """

    frame = fetch_historical_data(
        symbol="ICICIBANK",
        interval="day",
        days=100,
    )

    LOGGER.info(
        "Fetched %s rows for ICICIBANK",
        len(frame)
    )

    return frame
