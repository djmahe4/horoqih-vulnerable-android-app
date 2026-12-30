import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Annotated, Callable, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..db import transaction
from ..services.scoring import adjust_team_score
from ..services.waves import WaveError


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateWaveRequest(StrictModel):
    question_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    audience: Literal["selected_participant", "whole_team"] = "selected_participant"
    window_seconds: int = Field(default=30, ge=1, le=3600)


class RedrawRequest(StrictModel):
    team_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class AnswerRequest(StrictModel):
    answer: Literal["A", "B", "C", "D"]
    idempotency_key: uuid.UUID


class ScoreAdjustRequest(StrictModel):
    team_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    delta: int = Field(ge=-100000, le=100000)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class EventStateRequest(StrictModel):
    state: Literal["REGISTRATION_OPEN", "LIVE", "PAUSED", "COMPLETED"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def create_waves_router(
    *,
    get_db_dependency: Callable,
    participant_dependency: Callable,
    admin_dependency: Callable,
    csrf_dependency: Callable,
    make_api_error: Callable,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/me/state")
    def participant_state(
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        session: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        participant = connection.execute(
            """
            SELECT p.id, p.display_name, p.available, p.device_reg_id, t.id AS team_id,
                   t.alias, t.live_points
            FROM participants p JOIN teams t ON t.id = p.team_id
            WHERE p.id = ? AND p.team_id = ? AND p.device_reg_id = ?
            """,
            (session["participant_id"], session["team_id"], session["device_reg_id"]),
        ).fetchone()
        if participant is None:
            raise make_api_error(401, "UNAUTHORIZED", "Participant registration is no longer active.")
        rank = connection.execute(
            "SELECT COUNT(*) + 1 FROM teams WHERE live_points > ?",
            (participant["live_points"],),
        ).fetchone()[0]
        settings = dict(connection.execute("SELECT key, value FROM event_settings").fetchall())
        wave_service = request.app.state.wave_service
        wave = wave_service.participant_wave_state(
            connection,
            team_id=participant["team_id"],
            participant_id=participant["id"],
        )
        quizzes = wave_service.station_quiz_state(
            connection,
            team_id=participant["team_id"],
            participant_id=participant["id"],
        )
        gate_rows = connection.execute(
            """
            SELECT s.station_code, s.category, s.label, g.status, g.cooldown_until,
                   g.redraw_count, g.unlocked_at
            FROM stations s
            LEFT JOIN team_station_gates g
              ON g.station_code = s.station_code AND g.team_id = ?
            ORDER BY s.station_code
            """,
            (participant["team_id"],),
        ).fetchall()
        quiz_by_station = {quiz["station_code"]: quiz for quiz in quizzes}
        stations = [
            {
                "station_code": row["station_code"],
                "category": row["category"],
                "label": row["label"],
                "gate_status": row["status"] or "LOCKED",
                "cooldown_until": row["cooldown_until"],
                "redraw_count": row["redraw_count"] or 0,
                "unlocked_brief_url": (
                    f"/api/v1/ctf/{row['category']}/brief"
                    if row["status"] == "UNLOCKED"
                    else None
                ),
                "quiz": quiz_by_station.get(row["station_code"]),
            }
            for row in gate_rows
        ]
        snapshot = {
            "server_time": request.app.state.wave_service.now_iso(),
            "event": {
                "slug": settings["slug"],
                "title": settings["title"],
                "state": settings["state"],
                "board_status": "PROVISIONAL",
            },
            "participant": {
                "id": participant["id"],
                "device_reg_id": participant["device_reg_id"],
                "display_name": participant["display_name"],
                "available": bool(participant["available"]),
            },
            "team": {
                "id": participant["team_id"],
                "alias": participant["alias"],
                "live_points": participant["live_points"],
                "rank": rank,
                "ctf_status": "PENDING_JUDGING",
            },
            "active_wave": wave,
            "stations": stations,
        }
        etag_snapshot = {key: value for key, value in snapshot.items() if key != "server_time"}
        serialized = json.dumps(etag_snapshot, sort_keys=True, separators=(",", ":"))
        etag = f'"{hashlib.sha256(serialized.encode("utf-8")).hexdigest()}"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if request.headers.get("If-None-Match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(
            content=json.dumps(snapshot, sort_keys=True, separators=(",", ":")),
            media_type="application/json",
            headers=headers,
        )

    @router.post("/api/v1/waves/{wave_id}/submit", dependencies=[Depends(csrf_dependency)])
    def submit_wave(
        wave_id: str,
        body: AnswerRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        session: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        if not request.app.state.rate_limiter.allow_participant_submission(session["token_hash"]):
            raise make_api_error(
                429,
                "RATE_LIMITED",
                "Too many answer submissions. Please wait before trying again.",
            )
        try:
            return request.app.state.wave_service.submit_wave(
                connection,
                wave_id=wave_id,
                team_id=session["team_id"],
                participant_id=session["participant_id"],
                answer=body.answer,
                idempotency_key=str(body.idempotency_key),
            )
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/stations/{station_code}/quiz/submit", dependencies=[Depends(csrf_dependency)])
    def submit_station_quiz(
        station_code: str,
        body: AnswerRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        session: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        if not request.app.state.rate_limiter.allow_participant_submission(session["token_hash"]):
            raise make_api_error(
                429,
                "RATE_LIMITED",
                "Too many answer submissions. Please wait before trying again.",
            )
        try:
            return request.app.state.wave_service.submit_station(
                connection,
                station_code=station_code,
                team_id=session["team_id"],
                participant_id=session["participant_id"],
                answer=body.answer,
                idempotency_key=str(body.idempotency_key),
            )
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/waves", dependencies=[Depends(csrf_dependency)])
    def create_wave(
        body: CreateWaveRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.wave_service.create_wave(
                connection,
                question_id=body.question_id,
                audience=body.audience,
                window_seconds=body.window_seconds,
                admin_id=admin["admin_id"],
            )
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/waves/{wave_id}/open", dependencies=[Depends(csrf_dependency)])
    def open_wave(
        wave_id: str,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.wave_service.open_wave(connection, wave_id=wave_id)
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/waves/{wave_id}/close", dependencies=[Depends(csrf_dependency)])
    def close_wave(
        wave_id: str,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.wave_service.close_wave(connection, wave_id=wave_id)
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/waves/{wave_id}/reveal", dependencies=[Depends(csrf_dependency)])
    def reveal_wave(
        wave_id: str,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.wave_service.reveal_wave(connection, wave_id=wave_id)
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/waves/{wave_id}/redraw", dependencies=[Depends(csrf_dependency)])
    def redraw_wave(
        wave_id: str,
        body: RedrawRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.wave_service.redraw(
                connection,
                wave_id=wave_id,
                team_id=body.team_id,
                reason=body.reason,
                admin_id=admin["admin_id"],
            )
        except WaveError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.post("/api/v1/admin/scores/adjust", dependencies=[Depends(csrf_dependency)])
    def adjust_score(
        body: ScoreAdjustRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return adjust_team_score(
                connection,
                team_id=body.team_id,
                delta=body.delta,
                reason=body.reason,
                actor_admin_id=admin["admin_id"],
                created_at=request.app.state.wave_service.now_iso(),
            )
        except ValueError as exc:
            raise make_api_error(404, "TEAM_NOT_FOUND", str(exc)) from exc

    @router.post("/api/v1/admin/event/state", dependencies=[Depends(csrf_dependency)])
    def set_event_state(
        body: EventStateRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        now = request.app.state.wave_service.now_iso()
        with transaction(connection):
            connection.execute(
                "UPDATE event_settings SET value = ? WHERE key = 'state'",
                (body.state,),
            )
            connection.execute(
                """
                INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
                VALUES (?, 'EVENT_STATE_CHANGED', ?, ?, ?)
                """,
                (admin["admin_id"], body.state, body.reason, now),
            )
        return {"state": body.state, "updated_at": now}

    return router
