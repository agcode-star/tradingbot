import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional

from dotenv import load_dotenv
from kiteconnect import KiteConnect
from kiteconnect.exceptions import KiteException, TokenException


LOGGER = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
TOKEN_STORE_PATH = BASE_DIR / "logs" / "kite_session.json"


class KiteLoginError(Exception):
    """Raised when Kite authentication cannot be completed safely."""


@dataclass(frozen=True)
class KiteCredentials:
    api_key: str
    api_secret: str
    request_token: Optional[str] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


def _load_environment() -> None:
    load_dotenv(dotenv_path=ENV_PATH, override=False)


def _get_required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise KiteLoginError(
            f"Missing required environment variable: {name}. "
            f"Set it in {ENV_PATH.name} before starting the bot."
        )
    return value


def _get_optional_env(name: str) -> Optional[str]:
    value = os.getenv(name, "").strip()
    return value or None


def load_credentials() -> KiteCredentials:
    """Load Zerodha credentials from .env without exposing secrets in logs."""
    _load_environment()
    return KiteCredentials(
        api_key=_get_required_env("KITE_API_KEY"),
        api_secret=_get_required_env("KITE_API_SECRET"),
        request_token=_get_optional_env("KITE_REQUEST_TOKEN"),
        access_token=_get_optional_env("KITE_ACCESS_TOKEN"),
        refresh_token=_get_optional_env("KITE_REFRESH_TOKEN"),
    )


def _mask_token(token: Optional[str]) -> str:
    if not token:
        return "<missing>"
    if len(token) <= 8:
        return "*" * len(token)
    return f"{token[:4]}...{token[-4:]}"


def _ensure_token_dir() -> None:
    TOKEN_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    _ensure_token_dir()
    with NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f"{path.stem}_",
        suffix=".tmp",
        delete=False,
    ) as tmp_file:
        json.dump(payload, tmp_file, indent=2, sort_keys=True)
        tmp_file.flush()
        os.fsync(tmp_file.fileno())
        temp_path = Path(tmp_file.name)

    os.replace(temp_path, path)

    try:
        os.chmod(path, 0o600)
    except PermissionError:
        LOGGER.debug("Unable to tighten permissions on token store: %s", path)


def _read_token_store() -> dict[str, Any]:
    if not TOKEN_STORE_PATH.exists():
        return {}

    try:
        return json.loads(TOKEN_STORE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KiteLoginError(
            f"Token store is corrupted: {TOKEN_STORE_PATH}. "
            "Delete it and authenticate again."
        ) from exc


def _save_session_data(session_data: dict[str, Any]) -> None:
    stored_payload = {
        "api_key": session_data.get("api_key"),
        "access_token": session_data.get("access_token"),
        "refresh_token": session_data.get("refresh_token"),
        "public_token": session_data.get("public_token"),
        "user_id": session_data.get("user_id"),
        "login_time": str(session_data.get("login_time")) if session_data.get("login_time") else None,
    }
    _write_json_atomic(TOKEN_STORE_PATH, stored_payload)
    LOGGER.info(
        "Stored Kite session for user_id=%s at %s",
        stored_payload.get("user_id", "<unknown>"),
        TOKEN_STORE_PATH,
    )


def _load_stored_tokens() -> dict[str, Any]:
    data = _read_token_store()
    return {
        "api_key": data.get("api_key"),
        "access_token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
    }


def build_client(credentials: Optional[KiteCredentials] = None) -> KiteConnect:
    """Create a Kite client with sane production defaults."""
    creds = credentials or load_credentials()
    access_token = creds.access_token or _load_stored_tokens().get("access_token")
    return KiteConnect(api_key=creds.api_key, access_token=access_token, timeout=15)


def generate_session(request_token: Optional[str] = None) -> dict[str, Any]:
    """
    Exchange a Zerodha request token for a new access and refresh token pair.

    The request token can be passed directly or provided via KITE_REQUEST_TOKEN in .env.
    """
    creds = load_credentials()
    token = (request_token or creds.request_token or "").strip()
    if not token:
        raise KiteLoginError(
            "Request token is required to generate a new Kite session. "
            "Pass request_token explicitly or set KITE_REQUEST_TOKEN in .env."
        )

    client = KiteConnect(api_key=creds.api_key, timeout=15)
    session_data = client.generate_session(token, api_secret=creds.api_secret)
    session_data["api_key"] = creds.api_key
    _save_session_data(session_data)

    LOGGER.info(
        "Generated Kite session successfully. access_token=%s refresh_token=%s",
        _mask_token(session_data.get("access_token")),
        _mask_token(session_data.get("refresh_token")),
    )
    return session_data


def refresh_session(refresh_token: Optional[str] = None) -> dict[str, Any]:
    """Renew the current Kite access token using a stored or provided refresh token."""
    creds = load_credentials()
    stored = _load_stored_tokens()
    token = (refresh_token or creds.refresh_token or stored.get("refresh_token") or "").strip()
    if not token:
        raise KiteLoginError(
            "Refresh token is not available. Generate a fresh session first."
        )

    client = KiteConnect(api_key=creds.api_key, timeout=15)
    session_data = client.renew_access_token(token, api_secret=creds.api_secret)
    merged_session = {
        **stored,
        "api_key": creds.api_key,
        "refresh_token": session_data.get("refresh_token") or token,
        "access_token": session_data.get("access_token"),
        "public_token": session_data.get("public_token"),
        "user_id": session_data.get("user_id"),
        "login_time": session_data.get("login_time"),
    }
    _save_session_data(merged_session)

    LOGGER.info(
        "Refreshed Kite access token successfully. access_token=%s",
        _mask_token(session_data.get("access_token")),
    )
    return merged_session


_CLIENT_CACHE: Optional[KiteConnect] = None


def _clear_client_cache() -> None:
    global _CLIENT_CACHE
    _CLIENT_CACHE = None


def _validate_client_session(client: KiteConnect) -> None:
    """
    Make a lightweight authenticated call to confirm the current access token works.
    """
    client.profile()


def get_authenticated_client(
    request_token: Optional[str] = None,
    auto_refresh: bool = True,
) -> KiteConnect:
    """
    Return an authenticated Kite client.

    Validates via profile() only once per process — subsequent calls return
    the cached client directly, avoiding repeated HTTP round-trips during scans.

    Resolution order:
    1. Return cached client if already authenticated this session.
    2. Use access token from .env or token store and validate with profile().
    3. On expiry, refresh using refresh token if enabled.
    4. Fall back to a fresh session using request token.
    """
    global _CLIENT_CACHE

    if _CLIENT_CACHE is not None:
        return _CLIENT_CACHE

    creds = load_credentials()
    stored = _load_stored_tokens()
    access_token = creds.access_token or stored.get("access_token")
    client = KiteConnect(api_key=creds.api_key, access_token=access_token, timeout=15)

    if access_token:
        try:
            _validate_client_session(client)
            LOGGER.info("Using existing Kite access token.")
            _CLIENT_CACHE = client
            return client
        except TokenException:
            LOGGER.warning("Stored Kite access token expired or invalid.")
            _clear_client_cache()
        except KiteException as exc:
            raise KiteLoginError(f"Kite authentication check failed: {exc}") from exc

    if auto_refresh:
        try:
            refreshed = refresh_session()
            refreshed_client = KiteConnect(
                api_key=creds.api_key,
                access_token=refreshed["access_token"],
                timeout=15,
            )
            _validate_client_session(refreshed_client)
            LOGGER.info("Authenticated Kite client with refreshed token.")
            _CLIENT_CACHE = refreshed_client
            return refreshed_client
        except KiteLoginError:
            LOGGER.info("Refresh token unavailable; will try fresh login flow.")
        except TokenException:
            LOGGER.warning("Refresh token is invalid or expired.")
            _clear_client_cache()
        except KiteException as exc:
            raise KiteLoginError(f"Kite token refresh failed: {exc}") from exc

    session_data = generate_session(request_token=request_token)
    fresh_client = KiteConnect(
        api_key=creds.api_key,
        access_token=session_data["access_token"],
        timeout=15,
    )
    _validate_client_session(fresh_client)
    LOGGER.info("Authenticated Kite client with a newly generated session.")
    _CLIENT_CACHE = fresh_client
    return fresh_client


def get_login_url() -> str:
    """Return the Zerodha login URL for manual request-token generation."""
    creds = load_credentials()
    return KiteConnect(api_key=creds.api_key, timeout=15).login_url()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    try:
        print("Kite login URL:")
        print(get_login_url())
    except KiteLoginError as exc:
        LOGGER.error("%s", exc)
        raise SystemExit(1)
