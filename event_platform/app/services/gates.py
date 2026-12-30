import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from ..db import transaction
from .stations import STATIONS

COOLDOWN_SECONDS = 180
MAX_REDRAWS = 2
GateClock = Callable[[], datetime]
DeviceSelector = Callable[[Sequence[str]], str]
STATION_CATEGORIES = {station_code: category for station_code, category, _ in STATIONS}


class GateError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Gate clock must return a timezone-aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GateService:
    def __init__(
        self,
        *,
        clock: GateClock | None = None,
        device_selector: DeviceSelector | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._device_selector = device_selector or secrets.choice

    def _eligible_devices(self, connection: sqlite3.Connection, team_id: str) -> list[str]:
        rows = connection.execute(
            """
            SELECT device_reg_id
            FROM participants
            WHERE team_id = ? AND available = 1 AND device_reg_id IS NOT NULL
            ORDER BY slot_number
            """,
            (team_id,),
        ).fetchall()
        return [row["device_reg_id"] for row in rows]

    def _choose_device(self, candidates: Sequence[str]) -> str:
        if not candidates:
            raise GateError(409, "NEEDS_ADMIN", "No eligible participant device is available.")
        selected = self._device_selector(candidates)
        if selected not in candidates:
            raise RuntimeError("Gate device selector returned an ineligible device.")
        return selected

    def _record_assignment(
        self,
        connection: sqlite3.Connection,
        gate_id: str,
        device_reg_id: str,
        assignment_index: int,
        evaluated_at: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO team_station_gate_assignments(gate_id, device_reg_id, assignment_index, assigned_at)
            VALUES (?, ?, ?, ?)
            """,
            (gate_id, device_reg_id, assignment_index, evaluated_at),
        )

    def _response(
        self,
        *,
        verdict: str,
        station_code: str,
        gate_status: str,
        evaluated_at: str,
        cooldown_until: str | None,
        unlocked: bool,
        message: str,
    ) -> dict[str, object]:
        remaining = 0
        if cooldown_until is not None:
            remaining = max(
                0,
                int((parse_timestamp(cooldown_until) - parse_timestamp(evaluated_at)).total_seconds() + 0.999),
            )
        return {
            "verdict": verdict,
            "station_code": station_code,
            "gate_status": gate_status,
            "evaluated_at": evaluated_at,
            "cooldown_until": cooldown_until,
            "cooldown_remaining_sec": remaining,
            "message": message,
            "unlocked_brief_url": f"/api/v1/ctf/{self._category_for_station(station_code)}/brief" if unlocked else None,
        }

    def _category_for_station(self, station_code: str) -> str:
        category = STATION_CATEGORIES.get(station_code)
        if category is None:
            raise RuntimeError("Gate response requested for an unknown station.")
        return category

    def _record_scan(
        self,
        connection: sqlite3.Connection,
        gate_id: str,
        team_id: str,
        station_code: str,
        participant_id: str,
        device_reg_id: str,
        verdict: str,
        evaluated_at: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO gate_scan_attempts(
                gate_id, team_id, station_code, participant_id, device_reg_id, verdict, evaluated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (gate_id, team_id, station_code, participant_id, device_reg_id, verdict, evaluated_at),
        )

    def evaluate(
        self,
        connection: sqlite3.Connection,
        *,
        team_id: str,
        participant_id: str,
        device_reg_id: str,
        station_code: str,
    ) -> dict[str, object]:
        station = connection.execute(
            "SELECT station_code FROM stations WHERE station_code = ?",
            (station_code,),
        ).fetchone()
        if station is None:
            raise GateError(400, "INVALID_STATION", "Station code is not recognized.")

        evaluated_at = timestamp(self._clock())
        with transaction(connection):
            eligible = self._eligible_devices(connection, team_id)
            if device_reg_id not in eligible:
                raise GateError(403, "WRONG_PARTICIPANT", "This device is not eligible for this team.")

            gate = connection.execute(
                "SELECT * FROM team_station_gates WHERE team_id = ? AND station_code = ?",
                (team_id, station_code),
            ).fetchone()
            if gate is None:
                gate_id = f"gate_{uuid.uuid4().hex[:16]}"
                assigned = self._choose_device(eligible)
                connection.execute(
                    """
                    INSERT INTO team_station_gates(
                        id, team_id, station_code, status, assigned_device_reg_id, redraw_count,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, 'LOCKED', ?, 0, ?, ?)
                    """,
                    (gate_id, team_id, station_code, assigned, evaluated_at, evaluated_at),
                )
                self._record_assignment(connection, gate_id, assigned, 0, evaluated_at)
                gate = connection.execute(
                    "SELECT * FROM team_station_gates WHERE id = ?",
                    (gate_id,),
                ).fetchone()
            else:
                gate_id = gate["id"]

            if gate["status"] == "UNLOCKED":
                result = self._response(
                    verdict="ALREADY_UNLOCKED",
                    station_code=station_code,
                    gate_status="UNLOCKED",
                    evaluated_at=evaluated_at,
                    cooldown_until=None,
                    unlocked=True,
                    message="Station is already unlocked for your team.",
                )
                self._record_scan(
                    connection, gate_id, team_id, station_code, participant_id, device_reg_id,
                    "ALREADY_UNLOCKED", evaluated_at,
                )
                return result

            if gate["status"] == "NEEDS_ADMIN":
                result = self._response(
                    verdict="NEEDS_ADMIN",
                    station_code=station_code,
                    gate_status="NEEDS_ADMIN",
                    evaluated_at=evaluated_at,
                    cooldown_until=None,
                    unlocked=False,
                    message="An organiser needs to review this station.",
                )
                self._record_scan(
                    connection, gate_id, team_id, station_code, participant_id, device_reg_id,
                    "NEEDS_ADMIN", evaluated_at,
                )
                return result

            if gate["status"] == "COOLDOWN":
                cooldown_until = gate["cooldown_until"]
                if parse_timestamp(evaluated_at) < parse_timestamp(cooldown_until):
                    result = self._response(
                        verdict="COOLDOWN_ACTIVE",
                        station_code=station_code,
                        gate_status="COOLDOWN",
                        evaluated_at=evaluated_at,
                        cooldown_until=cooldown_until,
                        unlocked=False,
                        message="Station is cooling down. Please wait before trying again.",
                    )
                    self._record_scan(
                        connection, gate_id, team_id, station_code, participant_id, device_reg_id,
                        "COOLDOWN_ACTIVE", evaluated_at,
                    )
                    return result

                if gate["redraw_count"] < MAX_REDRAWS:
                    assigned_before = {
                        row["device_reg_id"]
                        for row in connection.execute(
                            "SELECT device_reg_id FROM team_station_gate_assignments WHERE gate_id = ?",
                            (gate_id,),
                        ).fetchall()
                    }
                    unused = [candidate for candidate in eligible if candidate not in assigned_before]
                    if not unused:
                        connection.execute(
                            """
                            UPDATE team_station_gates
                            SET status = 'NEEDS_ADMIN', cooldown_until = NULL, updated_at = ?
                            WHERE id = ?
                            """,
                            (evaluated_at, gate_id),
                        )
                        result = self._response(
                            verdict="NEEDS_ADMIN",
                            station_code=station_code,
                            gate_status="NEEDS_ADMIN",
                            evaluated_at=evaluated_at,
                            cooldown_until=None,
                            unlocked=False,
                            message="An organiser needs to review this station.",
                        )
                        self._record_scan(
                            connection, gate_id, team_id, station_code, participant_id, device_reg_id,
                            "NEEDS_ADMIN", evaluated_at,
                        )
                        return result
                    assigned = self._choose_device(unused)
                    redraw_count = gate["redraw_count"] + 1
                    assignment_index = connection.execute(
                        "SELECT COALESCE(MAX(assignment_index), -1) + 1 FROM team_station_gate_assignments WHERE gate_id = ?",
                        (gate_id,),
                    ).fetchone()[0]
                    self._record_assignment(connection, gate_id, assigned, assignment_index, evaluated_at)
                    connection.execute(
                        """
                        UPDATE team_station_gates
                        SET status = 'LOCKED', assigned_device_reg_id = ?, redraw_count = ?,
                            cooldown_until = NULL, updated_at = ?
                        WHERE id = ?
                        """,
                        (assigned, redraw_count, evaluated_at, gate_id),
                    )
                    gate = connection.execute(
                        "SELECT * FROM team_station_gates WHERE id = ?",
                        (gate_id,),
                    ).fetchone()
                else:
                    connection.execute(
                        """
                        UPDATE team_station_gates
                        SET status = 'LOCKED', cooldown_until = NULL, updated_at = ?
                        WHERE id = ?
                        """,
                        (evaluated_at, gate_id),
                    )
                    gate = connection.execute(
                        "SELECT * FROM team_station_gates WHERE id = ?",
                        (gate_id,),
                    ).fetchone()

            if device_reg_id == gate["assigned_device_reg_id"]:
                connection.execute(
                    """
                    UPDATE team_station_gates
                    SET status = 'UNLOCKED', cooldown_until = NULL, unlocked_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (evaluated_at, evaluated_at, gate_id),
                )
                verdict = "UNLOCKED"
                result = self._response(
                    verdict=verdict,
                    station_code=station_code,
                    gate_status="UNLOCKED",
                    evaluated_at=evaluated_at,
                    cooldown_until=None,
                    unlocked=True,
                    message="Station unlocked.",
                )
            else:
                cooldown_until = timestamp(
                    parse_timestamp(evaluated_at) + timedelta(seconds=COOLDOWN_SECONDS)
                )
                connection.execute(
                    """
                    UPDATE team_station_gates
                    SET status = 'COOLDOWN', cooldown_until = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (cooldown_until, evaluated_at, gate_id),
                )
                verdict = "WRONG_PARTICIPANT"
                result = self._response(
                    verdict=verdict,
                    station_code=station_code,
                    gate_status="COOLDOWN",
                    evaluated_at=evaluated_at,
                    cooldown_until=cooldown_until,
                    unlocked=False,
                    message="Wrong teammate scanned. Station locked for 180 seconds before reassignment.",
                )

            self._record_scan(
                connection, gate_id, team_id, station_code, participant_id, device_reg_id, verdict, evaluated_at
            )
            return result

    def override(
        self,
        connection: sqlite3.Connection,
        *,
        gate_id: str,
        actor_admin_id: str,
        action: str,
        reason: str,
    ) -> dict[str, object]:
        evaluated_at = timestamp(self._clock())
        with transaction(connection):
            gate = connection.execute(
                "SELECT * FROM team_station_gates WHERE id = ?",
                (gate_id,),
            ).fetchone()
            if gate is None:
                raise GateError(404, "GATE_NOT_FOUND", "Station gate was not found.")

            status = gate["status"]
            assigned_device_reg_id = gate["assigned_device_reg_id"]
            redraw_count = gate["redraw_count"]
            cooldown_until = gate["cooldown_until"]
            unlocked_at = gate["unlocked_at"]
            if action == "FORCE_UNLOCK":
                status = "UNLOCKED"
                cooldown_until = None
                unlocked_at = evaluated_at
            elif action == "CLEAR_COOLDOWN":
                if status == "COOLDOWN":
                    status = "LOCKED"
                    cooldown_until = None
            elif action == "REASSIGN":
                eligible = self._eligible_devices(connection, gate["team_id"])
                candidates = [device for device in eligible if device != assigned_device_reg_id]
                if not candidates:
                    status = "NEEDS_ADMIN"
                    cooldown_until = None
                else:
                    assigned_device_reg_id = self._choose_device(candidates)
                    assignment_index = connection.execute(
                        "SELECT COALESCE(MAX(assignment_index), -1) + 1 FROM team_station_gate_assignments WHERE gate_id = ?",
                        (gate_id,),
                    ).fetchone()[0]
                    self._record_assignment(
                        connection,
                        gate_id,
                        assigned_device_reg_id,
                        assignment_index,
                        evaluated_at,
                    )
                    status = "LOCKED"
                    cooldown_until = None
                    unlocked_at = None
            else:
                raise GateError(422, "VALIDATION_ERROR", "Override action is not recognized.")

            connection.execute(
                """
                UPDATE team_station_gates
                SET status = ?, assigned_device_reg_id = ?, redraw_count = ?, cooldown_until = ?,
                    unlocked_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, assigned_device_reg_id, redraw_count, cooldown_until, unlocked_at, evaluated_at, gate_id),
            )
            connection.execute(
                """
                INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (actor_admin_id, f"GATE_{action}", gate_id, reason, evaluated_at),
            )
            return {
                "gate_id": gate_id,
                "action": action,
                "gate_status": status,
                "redraw_count": redraw_count,
            }
