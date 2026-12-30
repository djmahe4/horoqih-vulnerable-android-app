import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..db import transaction


@dataclass(frozen=True)
class ScoringRules:
    wave_fast_bonuses: tuple[int, int] = (30, 15)
    station_fast_bonuses: tuple[int, int] = (30, 15)
    first_blood_bonus: int = 50


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fast_answer_bonus(
    submitted_at: datetime,
    opened_at: datetime,
    window_seconds: float,
    tiers: tuple[int, int],
) -> int:
    elapsed = max(0.0, (submitted_at - opened_at).total_seconds())
    if elapsed <= window_seconds * 0.33:
        return tiers[0]
    if elapsed <= window_seconds * 0.66:
        return tiers[1]
    return 0


def station_fast_answer_bonus(
    submitted_at: datetime,
    unlocked_at: datetime,
    tiers: tuple[int, int],
) -> int:
    elapsed = max(0.0, (submitted_at - unlocked_at).total_seconds())
    if elapsed <= 60:
        return tiers[0]
    if elapsed <= 120:
        return tiers[1]
    return 0


def add_ledger_entry(
    connection: sqlite3.Connection,
    *,
    team_id: str,
    delta: int,
    reason: str,
    source_type: str,
    source_id: str,
    created_at: str,
) -> None:
    if delta == 0:
        return
    connection.execute(
        """
        INSERT INTO score_ledger(team_id, delta, reason, source_type, source_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (team_id, delta, reason, source_type, source_id, created_at),
    )
    connection.execute(
        "UPDATE teams SET live_points = live_points + ? WHERE id = ?",
        (delta, team_id),
    )


def award_correct_submission(
    connection: sqlite3.Connection,
    *,
    team_id: str,
    source_type: str,
    source_id: str,
    base_points: int,
    fast_bonus: int,
    submitted_at: str,
    first_blood_bonus: int,
) -> dict[str, int]:
    awarded = {"base": 0, "fast_answer_bonus": 0, "first_blood_bonus": 0}
    add_ledger_entry(
        connection,
        team_id=team_id,
        delta=base_points,
        reason="BASE",
        source_type=source_type,
        source_id=source_id,
        created_at=submitted_at,
    )
    awarded["base"] = base_points
    add_ledger_entry(
        connection,
        team_id=team_id,
        delta=fast_bonus,
        reason="FAST_ANSWER_BONUS",
        source_type=source_type,
        source_id=source_id,
        created_at=submitted_at,
    )
    awarded["fast_answer_bonus"] = fast_bonus

    cursor = connection.execute(
        """
        INSERT INTO first_blood_awards(source_type, source_id, team_id, awarded_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(source_type, source_id) DO NOTHING
        """,
        (source_type, source_id, team_id, submitted_at),
    )
    if cursor.rowcount == 1:
        add_ledger_entry(
            connection,
            team_id=team_id,
            delta=first_blood_bonus,
            reason="FIRST_BLOOD_BONUS",
            source_type=source_type,
            source_id=source_id,
            created_at=submitted_at,
        )
        awarded["first_blood_bonus"] = first_blood_bonus
    return awarded


def adjust_team_score(
    connection: sqlite3.Connection,
    *,
    team_id: str,
    delta: int,
    reason: str,
    actor_admin_id: str,
    created_at: str,
) -> dict[str, Any]:
    with transaction(connection):
        team = connection.execute("SELECT id FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise ValueError("Team was not found.")
        source_id = f"adjust_{uuid.uuid4().hex}"
        add_ledger_entry(
            connection,
            team_id=team_id,
            delta=delta,
            reason="ADMIN_ADJUST",
            source_type="ADMIN",
            source_id=source_id,
            created_at=created_at,
        )
        connection.execute(
            """
            INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
            VALUES (?, 'SCORE_ADJUST', ?, ?, ?)
            """,
            (actor_admin_id, team_id, reason, created_at),
        )
        live_points = connection.execute(
            "SELECT live_points FROM teams WHERE id = ?",
            (team_id,),
        ).fetchone()["live_points"]
        return {"team_id": team_id, "delta": delta, "live_points": live_points}
