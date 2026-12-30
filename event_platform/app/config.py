import os
from pathlib import Path


DEFAULT_DATABASE_PATH = Path(__file__).resolve().parents[1] / "data" / "event_platform.db"


def database_path() -> Path:
    return Path(os.environ.get("DATABASE_PATH", str(DEFAULT_DATABASE_PATH))).expanduser()


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "false").strip().lower() in {"1", "true", "yes"}
