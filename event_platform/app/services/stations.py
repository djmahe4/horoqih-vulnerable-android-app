import sqlite3
from pathlib import Path

from ..db import connect

STATIONS = (
    ("STN-01", "web", "Station 1 — Web"),
    ("STN-02", "pwn", "Station 2 — Pwn"),
    ("STN-03", "stego", "Station 3 — Stego"),
    ("STN-04", "crypto", "Station 4 — Crypto"),
)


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
