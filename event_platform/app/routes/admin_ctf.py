import sqlite3
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..db import transaction
from ..services.challenges import (
    build_export_payload,
    export_payload_to_csv,
    finalise_event,
    import_judge_marks_csv,
    upsert_judge_mark,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JudgeMarkRequest(StrictModel):
    team_slug: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
    marks: int = Field(ge=0)
    max_marks: int = Field(gt=0)
    judge_notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


def create_admin_ctf_router(
    *,
    get_db_dependency: Callable,
    admin_dependency: Callable,
    csrf_dependency: Callable,
    make_api_error: Callable,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/admin/overview")
    def admin_overview(
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        teams = [dict(r) for r in connection.execute("SELECT id, alias, slug, live_points FROM teams ORDER BY alias COLLATE NOCASE ASC").fetchall()]
        participants = [dict(r) for r in connection.execute("SELECT id, team_id, slot_number, display_name, device_reg_id, available FROM participants ORDER BY team_id, slot_number").fetchall()]
        gates = [dict(r) for r in connection.execute("SELECT id, team_id, station_code, status, redraw_count, cooldown_until, unlocked_at FROM team_station_gates ORDER BY team_id, station_code").fetchall()]
        waves = [dict(r) for r in connection.execute("SELECT wave_id, question_id, audience, status, window_seconds, created_at, opened_at, closes_at, revealed_at FROM tech_rush_waves ORDER BY created_at DESC").fetchall()]
        question_ids = sorted(request.app.state.wave_service.questions.keys())
        return {
            "teams": teams,
            "participants": participants,
            "gates": gates,
            "waves": waves,
            "question_ids": question_ids,
        }

    @router.post("/api/v1/admin/ctf/judge-marks", dependencies=[Depends(csrf_dependency)])
    def record_judge_mark(
        body: JudgeMarkRequest,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            with transaction(connection):
                result = upsert_judge_mark(
                    connection,
                    team_slug=body.team_slug,
                    category=body.category,
                    marks=body.marks,
                    max_marks=body.max_marks,
                    judge_notes=body.judge_notes,
                    admin_id=admin["admin_id"],
                )
        except ValueError as exc:
            raise make_api_error(422, "VALIDATION_ERROR", str(exc))
        except LookupError as exc:
            raise make_api_error(404, "TEAM_NOT_FOUND", str(exc))
        except sqlite3.IntegrityError as exc:
            raise make_api_error(409, "INTEGRITY_ERROR", f"Database constraint failed: {exc}")
        return {"judge_mark": result}

    @router.post("/api/v1/admin/ctf/judge-marks/import", dependencies=[Depends(csrf_dependency)])
    def import_judge_marks(
        file: Annotated[UploadFile, File(...)],
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        max_csv_bytes = 512 * 1024
        raw_bytes = file.file.read(max_csv_bytes + 1)
        if len(raw_bytes) > max_csv_bytes:
            raise make_api_error(413, "PAYLOAD_TOO_LARGE", "CSV file exceeds the 512 KB limit.")
        try:
            csv_text = raw_bytes.decode("utf-8")
            with transaction(connection):
                imported = import_judge_marks_csv(
                    connection,
                    csv_text=csv_text,
                    admin_id=admin["admin_id"],
                )
        except UnicodeDecodeError:
            raise make_api_error(422, "VALIDATION_ERROR", "CSV file must be UTF-8 encoded.")
        except ValueError as exc:
            raise make_api_error(422, "VALIDATION_ERROR", str(exc))
        except LookupError as exc:
            raise make_api_error(404, "TEAM_NOT_FOUND", str(exc))
        except sqlite3.IntegrityError as exc:
            raise make_api_error(409, "INTEGRITY_ERROR", f"Database constraint failed: {exc}")
        return {"imported_count": len(imported), "judge_marks": imported}

    @router.post("/api/v1/admin/event/finalise", dependencies=[Depends(csrf_dependency)])
    def finalise(
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        with transaction(connection):
            return finalise_event(connection, admin_id=admin["admin_id"])

    @router.get("/api/v1/admin/export")
    def export_event(
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
        format: str = Query(default="json", pattern="^(json|csv)$"),
    ):
        payload = build_export_payload(connection)
        if format == "csv":
            csv_content = export_payload_to_csv(payload)
            return Response(
                content=csv_content,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="event_export.csv"'},
            )
        return payload

    return router
