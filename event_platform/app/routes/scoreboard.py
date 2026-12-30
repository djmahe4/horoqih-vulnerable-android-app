import sqlite3
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, Request


def create_scoreboard_router(*, get_db_dependency: Callable) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/scoreboard")
    def scoreboard(
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
    ):
        settings = dict(connection.execute("SELECT key, value FROM event_settings").fetchall())
        standings = connection.execute(
            """
            SELECT t.id, t.alias, t.live_points,
                   (SELECT COUNT(*) FROM first_blood_awards f WHERE f.team_id = t.id) AS first_blood_count,
                   (SELECT COUNT(*) FROM team_station_gates g
                    WHERE g.team_id = t.id AND g.status = 'UNLOCKED') AS stations_unlocked
            FROM teams t
            ORDER BY t.live_points DESC, t.alias COLLATE NOCASE ASC
            """
        ).fetchall()
        active_wave = connection.execute(
            """
            SELECT w.wave_id, w.status, w.question_id
            FROM tech_rush_waves w
            WHERE w.status IN ('OPEN', 'CLOSED', 'REVEALED')
            ORDER BY w.created_at DESC
            LIMIT 1
            """
        ).fetchone()
        active_wave_summary = None
        if active_wave:
            question = request.app.state.wave_service.questions.get(active_wave["question_id"])
            active_wave_summary = {
                "wave_id": active_wave["wave_id"],
                "status": active_wave["status"],
                "topic": question["topic"] if question else None,
            }
        return {
            "server_time": request.app.state.wave_service.now_iso(),
            "event_state": settings["state"],
            "board_status": "PROVISIONAL",
            "active_wave_summary": active_wave_summary,
            "standings": [
                {
                    "rank": index,
                    "team_alias": row["alias"],
                    "live_points": row["live_points"],
                    "ctf_marks": 0,
                    "total_points": row["live_points"],
                    "first_blood_count": row["first_blood_count"],
                    "stations_unlocked": row["stations_unlocked"],
                    "ctf_status": "PENDING_JUDGING",
                }
                for index, row in enumerate(standings, start=1)
            ],
        }

    return router
