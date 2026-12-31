import sqlite3
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from ..services.challenges import (
    CATEGORIES,
    DEFAULT_CTF_BASE_DIR,
    IdempotencyConflictError,
    is_station_unlocked,
    record_ctf_submission,
    resolve_participant_file,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CtfSubmitRequest(StrictModel):
    flag_or_note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    idempotency_key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


def create_ctf_router(
    *,
    get_db_dependency: Callable,
    participant_dependency: Callable,
    csrf_dependency: Callable,
    make_api_error: Callable,
) -> APIRouter:
    router = APIRouter()

    def _get_base_dir(request: Request):
        return getattr(request.app.state, "ctf_base_dir", DEFAULT_CTF_BASE_DIR)

    def _get_team_slug(connection: sqlite3.Connection, team_id: str) -> str:
        row = connection.execute("SELECT slug FROM teams WHERE id = ?", (team_id,)).fetchone()
        if row is None:
            raise make_api_error(404, "TEAM_NOT_FOUND", "Team was not found.")
        return row["slug"]

    def _check_access(connection: sqlite3.Connection, team_id: str, category: str) -> None:
        if category not in CATEGORIES:
            raise make_api_error(404, "CATEGORY_NOT_FOUND", "Challenge category was not found.")
        if not is_station_unlocked(connection, team_id, category):
            raise make_api_error(
                403,
                "STATION_LOCKED",
                "Unlock this category's QR station gate before accessing the challenge.",
            )

    @router.get("/api/v1/ctf/{category}/brief")
    def get_brief(
        category: str,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        participant: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        _check_access(connection, participant["team_id"], category)
        team_slug = _get_team_slug(connection, participant["team_id"])
        base_dir = _get_base_dir(request)
        try:
            brief_path = resolve_participant_file(base_dir, team_slug, category, "README.md")
        except (ValueError, FileNotFoundError):
            raise make_api_error(404, "BRIEF_NOT_FOUND", "Challenge brief was not found.")
        participant_dir = brief_path.parent
        files = sorted(p.name for p in participant_dir.iterdir() if p.is_file() and not p.is_symlink())
        return {
            "category": category,
            "team_slug": team_slug,
            "brief_markdown": brief_path.read_text(encoding="utf-8"),
            "files": files,
        }

    @router.get("/api/v1/ctf/{category}/files/{filename}")
    def download_file(
        category: str,
        filename: str,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        participant: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        _check_access(connection, participant["team_id"], category)
        team_slug = _get_team_slug(connection, participant["team_id"])
        base_dir = _get_base_dir(request)
        try:
            target = resolve_participant_file(base_dir, team_slug, category, filename)
        except ValueError:
            raise make_api_error(400, "INVALID_PATH", "Requested filename is not allowed.")
        except FileNotFoundError:
            raise make_api_error(404, "FILE_NOT_FOUND", "Requested artifact was not found.")
        return FileResponse(path=target, filename=target.name, media_type="application/octet-stream")

    @router.post("/api/v1/ctf/{category}/submit", dependencies=[Depends(csrf_dependency)])
    def submit_ctf(
        category: str,
        body: CtfSubmitRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        participant: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        _check_access(connection, participant["team_id"], category)
        limiter = request.app.state.rate_limiter
        session_key = f"ctf:{participant['participant_id']}"
        if not limiter.allow_participant_submission(session_key):
            raise make_api_error(429, "RATE_LIMITED", "Too many submissions. Please wait before trying again.")
        try:
            return record_ctf_submission(
                connection,
                team_id=participant["team_id"],
                participant_id=participant["participant_id"],
                category=category,
                flag_or_note=body.flag_or_note,
                idempotency_key=body.idempotency_key,
            )
        except IdempotencyConflictError as exc:
            raise make_api_error(409, "IDEMPOTENCY_CONFLICT", str(exc))

    return router
