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
        board_status = settings.get("board_status", "PROVISIONAL")
        order_by = (
            "(t.live_points + COALESCE((SELECT SUM(m.marks) FROM ctf_judge_marks m WHERE m.team_id = t.id), 0)) DESC, t.alias COLLATE NOCASE ASC"
            if board_status == "FINAL"
            else "t.live_points DESC, t.alias COLLATE NOCASE ASC"
        )
        standings = connection.execute(
            f"""
            SELECT t.id, t.alias, t.live_points,
                   COALESCE((SELECT SUM(m.marks) FROM ctf_judge_marks m WHERE m.team_id = t.id), 0) AS ctf_marks,
                   (SELECT COUNT(*) FROM ctf_judge_marks m WHERE m.team_id = t.id) AS ctf_graded_count,
                   (SELECT COUNT(*) FROM first_blood_awards f WHERE f.team_id = t.id) AS first_blood_count,
                   (SELECT COUNT(*) FROM team_station_gates g
                    WHERE g.team_id = t.id AND g.status = 'UNLOCKED') AS stations_unlocked
            FROM teams t
            ORDER BY {order_by}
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
            "board_status": board_status,
            "active_wave_summary": active_wave_summary,
            "standings": [
                {
                    "rank": index,
                    "team_alias": row["alias"],
                    "live_points": row["live_points"],
                    "ctf_marks": row["ctf_marks"] if board_status == "FINAL" else 0,
                    "total_points": row["live_points"] + (row["ctf_marks"] if board_status == "FINAL" else 0),
                    "first_blood_count": row["first_blood_count"],
                    "stations_unlocked": row["stations_unlocked"],
                    "ctf_status": "GRADED" if board_status == "FINAL" else "PENDING_JUDGING",
                }
                for index, row in enumerate(standings, start=1)
            ],
        }

    return router
