import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..db import connect

STATIONS = (
    ("STN-01", "web", "Station 1 — Web"),
    ("STN-02", "pwn", "Station 2 — Pwn"),
    ("STN-03", "stego", "Station 3 — Stego"),
    ("STN-04", "crypto", "Station 4 — Crypto"),
)
STATION_CODES = frozenset(station_code for station_code, _, _ in STATIONS)


def normalize_station_code(value: str) -> str:
    candidate = value.strip()
    if candidate.upper() in STATION_CODES:
        return candidate.upper()
    try:
        parsed = urlsplit(candidate)
        query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise ValueError("Station input must be a known code or a station QR URL.") from exc
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.fragment
        or set(query) != {"station"}
        or len(query["station"]) != 1
        or query["station"][0].upper() not in STATION_CODES
    ):
        raise ValueError("Station input must be a known code or a station QR URL.")
    return query["station"][0].upper()


def seed_stations(connection: sqlite3.Connection) -> None:
    connection.executemany(
        "INSERT OR IGNORE INTO stations(station_code, category, label) VALUES (?, ?, ?)",
        STATIONS,
    )


def seed_database_stations(database_path: str | Path) -> None:
    connection = connect(database_path)
    try:
        seed_stations(connection)
    finally:
        connection.close()
