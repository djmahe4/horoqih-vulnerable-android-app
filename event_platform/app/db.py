import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path: str | Path) -> sqlite3.Connection:
    database_path = Path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        database_path,
        timeout=10,
        isolation_level=None,
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(path: str | Path) -> None:
    connection = connect(path)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        session_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(sessions)").fetchall()
        }
        if "last_seen_at" not in session_columns:
            connection.execute("ALTER TABLE sessions ADD COLUMN last_seen_at TEXT")
            connection.execute("UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL")

        ledger_sql_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'score_ledger'"
        ).fetchone()
        if ledger_sql_row and "CTF_JUDGE_MARK" not in (ledger_sql_row["sql"] or ""):
            connection.executescript(
                """
                PRAGMA foreign_keys = OFF;
                BEGIN IMMEDIATE;
                DROP TRIGGER IF EXISTS score_ledger_no_update;
                DROP TRIGGER IF EXISTS score_ledger_no_delete;
                CREATE TABLE score_ledger_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                    delta INTEGER NOT NULL,
                    reason TEXT NOT NULL CHECK (reason IN ('BASE', 'FAST_ANSWER_BONUS', 'FIRST_BLOOD_BONUS', 'ADMIN_ADJUST', 'CTF_JUDGE_MARK')),
                    source_type TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                INSERT INTO score_ledger_new(id, team_id, delta, reason, source_type, source_id, created_at)
                    SELECT id, team_id, delta, reason, source_type, source_id, created_at FROM score_ledger;
                DROP TABLE score_ledger;
                ALTER TABLE score_ledger_new RENAME TO score_ledger;
                CREATE INDEX IF NOT EXISTS idx_score_ledger_team ON score_ledger(team_id, id);
                CREATE TRIGGER IF NOT EXISTS score_ledger_no_update
                BEFORE UPDATE ON score_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'score_ledger is immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS score_ledger_no_delete
                BEFORE DELETE ON score_ledger
                BEGIN
                    SELECT RAISE(ABORT, 'score_ledger is immutable');
                END;
                COMMIT;
                PRAGMA foreign_keys = ON;
                """
            )
    finally:
        connection.close()


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except Exception:
        connection.rollback()
        raise
    else:
        connection.commit()
