import sqlite3
import struct
import zlib
from binascii import crc32
from typing import Annotated, Callable, Literal
from urllib.parse import quote

import qrcode
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from ..config import configured_public_base_url
from ..services.stations import normalize_station_code
from ..services.gates import GateError


def png_from_qr_matrix(matrix: list[list[bool]], scale: int = 10) -> bytes:
    width = len(matrix) * scale
    pixels = bytearray()
    for row in matrix:
        scaled_row = b"".join(bytes((0 if cell else 255,)) * scale for cell in row)
        for _ in range(scale):
            pixels.append(0)
            pixels.extend(scaled_row)

    def chunk(name: bytes, data: bytes) -> bytes:
        content = name + data
        return struct.pack(">I", len(data)) + content + struct.pack(">I", crc32(content) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScanRequest(StrictModel):
    station_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]
    device_reg_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class GateOverrideRequest(StrictModel):
    action: Literal["FORCE_UNLOCK", "CLEAR_COOLDOWN", "REASSIGN"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def create_qr_router(
    *,
    get_db_dependency: Callable,
    participant_dependency: Callable,
    admin_dependency: Callable,
    csrf_dependency: Callable,
    make_api_error: Callable,
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/v1/qr/scan")
    def scan_station(
        body: ScanRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        session: Annotated[sqlite3.Row, Depends(participant_dependency)],
        _: Annotated[None, Depends(csrf_dependency)],
    ):
        if body.device_reg_id != session["device_reg_id"]:
            raise make_api_error(403, "WRONG_PARTICIPANT", "Device registration does not match this session.")
        if not request.app.state.rate_limiter.allow_gate_scan(session["token_hash"]):
            raise make_api_error(
                429,
                "RATE_LIMITED",
                "Too many station scans. Please wait before trying again.",
            )
        try:
            station_code = normalize_station_code(body.station_code)
            return request.app.state.gate_service.evaluate(
                connection,
                team_id=session["team_id"],
                participant_id=session["participant_id"],
                device_reg_id=session["device_reg_id"],
                station_code=station_code,
            )
        except ValueError as exc:
            raise make_api_error(422, "INVALID_STATION", str(exc)) from exc
        except GateError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    @router.get("/api/v1/admin/stations/{station_code}/qr.png")
    def station_qr(
        station_code: str,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        station = connection.execute(
            "SELECT station_code FROM stations WHERE station_code = ?",
            (station_code,),
        ).fetchone()
        if station is None:
            raise make_api_error(404, "INVALID_STATION", "Station code is not recognized.")
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=4,
        )
        base_url = configured_public_base_url()
        payload = f"{base_url}/?station={quote(station_code)}" if base_url else station_code
        qr.add_data(payload)
        qr.make(fit=True)
        png = png_from_qr_matrix(qr.get_matrix(), scale=qr.box_size)
        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @router.post(
        "/api/v1/admin/gates/{gate_id}/override",
        dependencies=[Depends(csrf_dependency)],
    )
    def override_gate(
        gate_id: str,
        body: GateOverrideRequest,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db_dependency)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        try:
            return request.app.state.gate_service.override(
                connection,
                gate_id=gate_id,
                actor_admin_id=admin["admin_id"],
                action=body.action,
                reason=body.reason,
            )
        except GateError as exc:
            raise make_api_error(exc.status_code, exc.code, exc.message, exc.details) from exc

    return router
