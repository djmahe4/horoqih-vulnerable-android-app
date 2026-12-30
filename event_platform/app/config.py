import os
from pathlib import Path


DEFAULT_DATABASE_PATH = Path(__file__).resolve().parents[1] / "data" / "event_platform.db"
DEFAULT_SESSION_TTL_SECONDS = 6 * 60 * 60


def database_path() -> Path:
    return Path(os.environ.get("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))).expanduser()


def configured_secret_key() -> str:
    return os.environ.get("SECRET_KEY", "").strip()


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
