import os
from pathlib import Path
from urllib.parse import urlsplit


DEFAULT_DATABASE_PATH = Path(__file__).resolve().parents[1] / "data" / "event_platform.db"
DEFAULT_SESSION_TTL_SECONDS = 6 * 60 * 60


def database_path() -> Path:
    return Path(os.environ.get("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))).expanduser()


def configured_secret_key() -> str:
    return os.environ.get("SECRET_KEY", "").strip()


def configured_public_base_url() -> str | None:
    raw_value = os.environ.get("PUBLIC_BASE_URL", "").strip()
    if not raw_value:
        return None
    if "?" in raw_value or "#" in raw_value:
        raise ValueError("PUBLIC_BASE_URL must be an HTTP(S) origin without credentials, path, query, or fragment.")
    try:
        parsed = urlsplit(raw_value)
    except ValueError as exc:
        raise ValueError("PUBLIC_BASE_URL must be a valid HTTP(S) origin.") from exc
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("PUBLIC_BASE_URL must be an HTTP(S) origin without credentials, path, query, or fragment.")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("PUBLIC_BASE_URL must contain a valid port when one is specified.") from exc
    normalized = f"{parsed.scheme}://{parsed.netloc}"
    if raw_value.rstrip("/") != normalized:
        raise ValueError("PUBLIC_BASE_URL must be an HTTP(S) origin without credentials, path, query, or fragment.")
    return normalized


def configured_session_ttl_seconds() -> int:
    raw_value = os.environ.get("SESSION_TTL_SECONDS", str(DEFAULT_SESSION_TTL_SECONDS))
    try:
        seconds = int(raw_value)
    except ValueError as exc:
        raise ValueError("SESSION_TTL_SECONDS must be a positive integer") from exc
    if seconds <= 0:
        raise ValueError("SESSION_TTL_SECONDS must be a positive integer")
    return seconds


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "false").strip().lower() in {"1", "true", "yes"}
