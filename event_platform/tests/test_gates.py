import struct
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import qrcode
import pytest
from fastapi.testclient import TestClient

from app.config import configured_public_base_url
from app.db import connect
from app.main import create_app
from app.routes.qr import png_from_qr_matrix
from app.services.stations import normalize_station_code
from conftest import create_team, csrf_headers, join_participant, setup_admin

SECRET_KEY = "test-only-secret-key-with-at-least-32-bytes"
BASE_TIME = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "public_base_url",
    [
        "http://host/?",
        "http://host/#",
        "http://host/subpath",
        "ftp://host",
        "http://",
        "http://host:invalid",
        "http://user:pass@host",
    ],
)
def test_public_base_url_rejects_malformed_values_and_create_app_fails_fast(
    monkeypatch, tmp_path, public_base_url
):
    monkeypatch.setenv("PUBLIC_BASE_URL", public_base_url)
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        configured_public_base_url()
    with pytest.raises(ValueError, match="PUBLIC_BASE_URL"):
        create_app(tmp_path / "invalid-url.sqlite3", secret_key=SECRET_KEY)


@pytest.mark.parametrize(
    "public_base_url",
    [
        "http://192.168.1.100:8000",
        "http://192.168.1.100:8000/",
    ],
)
def test_public_base_url_normalizes_valid_origins(monkeypatch, tmp_path, public_base_url):
    monkeypatch.setenv("PUBLIC_BASE_URL", public_base_url)
    expected = "http://192.168.1.100:8000"
    assert configured_public_base_url() == expected
    app = create_app(tmp_path / "valid-url.sqlite3", secret_key=SECRET_KEY)
    assert app.state.public_base_url == expected


class MutableClock:
    def __init__(self, value: datetime = BASE_TIME):
        self.value = value
        self.lock = threading.Lock()

    def __call__(self) -> datetime:
        with self.lock:
            return self.value

    def advance(self, seconds: int) -> None:
        with self.lock:
            self.value += timedelta(seconds=seconds)


@pytest.fixture
def gate_client(tmp_path):
    clock = MutableClock()
    app = create_app(
        tmp_path / "gates.sqlite3",
        secret_key=SECRET_KEY,
        gate_clock=clock,
        gate_device_selector=lambda candidates: candidates[0],
    )
    with TestClient(app) as client:
        yield client, clock


def provision_team(admin_client, alias: str, member_count: int = 4):
    team = create_team(admin_client, alias)
    members = []
    for index, slot in enumerate(team["join_codes"][:member_count], start=1):
        member_client = TestClient(admin_client.app)
        response = join_participant(member_client, slot["join_code"], f"{alias} Player {index}")
        assert response.status_code == 200
        members.append(
            {
                "client": member_client,
                "participant_id": slot["participant_id"],
                "device_reg_id": response.json()["device_reg_id"],
            }
        )
    return team, members


def scan(member, station_code="STN-01", device_reg_id=None):
    participant_client = member["client"]
    response = participant_client.post(
        "/api/v1/qr/scan",
        headers={"X-CSRF-Token": participant_client.cookies["qrheist_csrf"]},
        json={
            "station_code": station_code,
            "device_reg_id": device_reg_id or member["device_reg_id"],
        },
    )
    return response


def gate_record(client, team_id: str, station_code: str = "STN-01"):
    connection = connect(client.app.state.database_path)
    try:
        row = connection.execute(
            "SELECT * FROM team_station_gates WHERE team_id = ? AND station_code = ?",
            (team_id, station_code),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def test_stations_are_seeded_and_admin_qr_is_png_encoding_only_station_code(gate_client, monkeypatch):
    client, _ = gate_client
    setup_admin(client)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    connection = connect(client.app.state.database_path)
    try:
        stations = {
            row["station_code"]: row["category"]
            for row in connection.execute("SELECT station_code, category FROM stations")
        }
    finally:
        connection.close()
    assert stations == {
        "STN-01": "web",
        "STN-02": "pwn",
        "STN-03": "stego",
        "STN-04": "crypto",
    }

    response = client.get("/api/v1/admin/stations/STN-01/qr.png")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", response.content[16:24])
    assert width == height

    expected_qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    expected_qr.add_data("STN-01")
    expected_qr.make(fit=True)
    assert response.content == png_from_qr_matrix(expected_qr.get_matrix())


def test_admin_qr_encodes_public_base_url_and_station_scan_accepts_wrapped_url(
    gate_client, monkeypatch, tmp_path
):
    client, _ = gate_client
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://192.168.1.100:8000")
    qr_app = create_app(tmp_path / "public-url.sqlite3", secret_key=SECRET_KEY)
    with TestClient(qr_app) as qr_client:
        setup_admin(qr_client)

        response = qr_client.get("/api/v1/admin/stations/STN-02/qr.png")
        assert response.status_code == 200
        expected_qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=4,
        )
        expected_qr.add_data("http://192.168.1.100:8000/?station=STN-02")
        expected_qr.make(fit=True)
        assert response.content == png_from_qr_matrix(expected_qr.get_matrix())

    setup_admin(client)
    _, members = provision_team(client, "Alpha")
    participant = members[0]["client"]
    url_scan = participant.post(
        "/api/v1/qr/scan",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={
            "station_code": "http://192.168.1.100:8000/?station=STN-02",
            "device_reg_id": members[0]["device_reg_id"],
        },
    )
    assert url_scan.status_code == 200
    assert url_scan.json()["verdict"] == "UNLOCKED"
    assert normalize_station_code("STN-02") == "STN-02"
    assert normalize_station_code("http://192.168.1.100:8000/?station=stn-02") == "STN-02"

    for invalid in (
        "https://example.org/?station=STN-02&station=STN-01",
        "https://example.org/?station=STN-02&admin=true",
        "javascript:alert(1)?station=STN-02",
        "https://user:pass@example.org/?station=STN-02",
        "https://example.org/judge/?station=STN-02",
    ):
        with pytest.raises(ValueError):
            normalize_station_code(invalid)
        rejected = participant.post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
            json={"station_code": invalid, "device_reg_id": members[0]["device_reg_id"]},
        )
        assert rejected.status_code == 422
        assert rejected.json()["error"]["code"] == "INVALID_STATION"


def test_initial_wrong_scan_starts_180_second_cooldown_without_leaking_assignee(gate_client):
    client, clock = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")

    wrong = scan(members[1])
    assert wrong.status_code == 200
    verdict = wrong.json()
    assert verdict["verdict"] == "WRONG_PARTICIPANT"
    assert verdict["gate_status"] == "COOLDOWN"
    assert verdict["cooldown_remaining_sec"] == 180
    assert verdict["cooldown_until"] == "2026-12-30T10:03:00Z"
    assert members[0]["device_reg_id"] not in wrong.text
    assert members[0]["participant_id"] not in wrong.text

    record = gate_record(client, team["team"]["id"])
    assert record["redraw_count"] == 0
    assert record["assigned_device_reg_id"] == members[0]["device_reg_id"]
    clock.advance(40)
    repeated = scan(members[2]).json()
    assert repeated["verdict"] == "COOLDOWN_ACTIVE"
    assert repeated["cooldown_remaining_sec"] == 140
    assert repeated["cooldown_until"] == verdict["cooldown_until"]
    assert gate_record(client, team["team"]["id"])["redraw_count"] == 0


def test_cooldown_redraws_twice_then_third_assignee_is_fixed(gate_client):
    client, clock = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")

    assert scan(members[1]).json()["verdict"] == "WRONG_PARTICIPANT"
    clock.advance(180)
    assert scan(members[0]).json()["verdict"] == "WRONG_PARTICIPANT"
    after_first_redraw = gate_record(client, team["team"]["id"])
    assert after_first_redraw["redraw_count"] == 1
    assert after_first_redraw["assigned_device_reg_id"] == members[1]["device_reg_id"]

    clock.advance(180)
    assert scan(members[0]).json()["verdict"] == "WRONG_PARTICIPANT"
    after_second_redraw = gate_record(client, team["team"]["id"])
    assert after_second_redraw["redraw_count"] == 2
    third_assignee = after_second_redraw["assigned_device_reg_id"]
    assert third_assignee == members[2]["device_reg_id"]

    clock.advance(180)
    fixed_wrong = scan(members[0]).json()
    assert fixed_wrong["verdict"] == "WRONG_PARTICIPANT"
    after_fixed_wrong = gate_record(client, team["team"]["id"])
    assert after_fixed_wrong["redraw_count"] == 2
    assert after_fixed_wrong["assigned_device_reg_id"] == third_assignee

    clock.advance(180)
    fixed_match = scan(members[2]).json()
    assert fixed_match["verdict"] == "UNLOCKED"
    assert gate_record(client, team["team"]["id"])["redraw_count"] == 2


def test_success_unlocks_once_and_repeats_are_already_unlocked(gate_client):
    client, _ = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")

    unlocked = scan(members[0]).json()
    assert unlocked["verdict"] == "UNLOCKED"
    assert unlocked["gate_status"] == "UNLOCKED"
    assert unlocked["unlocked_brief_url"] == "/api/v1/ctf/web/brief"
    first_record = gate_record(client, team["team"]["id"])
    repeated = scan(members[1]).json()
    assert repeated["verdict"] == "ALREADY_UNLOCKED"
    assert gate_record(client, team["team"]["id"])["unlocked_at"] == first_record["unlocked_at"]


def test_same_static_station_is_independent_between_teams(gate_client):
    client, _ = gate_client
    setup_admin(client)
    alpha, alpha_members = provision_team(client, "Alpha")
    beta, beta_members = provision_team(client, "Beta")

    assert scan(alpha_members[1]).json()["verdict"] == "WRONG_PARTICIPANT"
    assert scan(beta_members[0]).json()["verdict"] == "UNLOCKED"
    assert gate_record(client, alpha["team"]["id"])["status"] == "COOLDOWN"
    assert gate_record(client, beta["team"]["id"])["status"] == "UNLOCKED"


def test_scan_rejects_device_id_not_bound_to_session(gate_client):
    client, _ = gate_client
    setup_admin(client)
    _, members = provision_team(client, "Alpha")

    response = scan(members[0], device_reg_id=members[1]["device_reg_id"])
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "WRONG_PARTICIPANT"
    assert gate_record(client, "unknown-team") is None


def test_scan_requires_csrf_and_is_rate_limited_per_session(gate_client):
    client, _ = gate_client
    setup_admin(client)
    _, members = provision_team(client, "Alpha")
    client.app.state.rate_limiter.configure(gate_scan_limit=2)
    participant = members[0]["client"]

    missing_csrf = participant.post(
        "/api/v1/qr/scan",
        json={"station_code": "STN-01", "device_reg_id": members[0]["device_reg_id"]},
    )
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["error"]["code"] == "CSRF_FAILED"

    assert scan(members[0]).json()["verdict"] == "UNLOCKED"
    assert scan(members[0]).json()["verdict"] == "ALREADY_UNLOCKED"
    limited = scan(members[0])
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"

    other_session = scan(members[1])
    assert other_session.status_code == 200
    assert other_session.json()["verdict"] == "ALREADY_UNLOCKED"


def test_concurrent_correct_scans_unlock_exactly_once(gate_client):
    client, _ = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    scan_headers = {"X-CSRF-Token": members[0]["client"].cookies["qrheist_csrf"]}
    session_cookies = dict(members[0]["client"].cookies)
    barrier = threading.Barrier(2)

    def concurrent_scan():
        scanner = TestClient(client.app)
        scanner.cookies.update(session_cookies)
        barrier.wait()
        return scanner.post(
            "/api/v1/qr/scan",
            headers=scan_headers,
            json={
                "station_code": "STN-01",
                "device_reg_id": members[0]["device_reg_id"],
            },
        ).json()["verdict"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        verdicts = list(executor.map(lambda _: concurrent_scan(), range(2)))
    assert sorted(verdicts) == ["ALREADY_UNLOCKED", "UNLOCKED"]
    connection = connect(client.app.state.database_path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM team_station_gates WHERE team_id = ? AND status = 'UNLOCKED'",
            (team["team"]["id"],),
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM gate_scan_attempts WHERE team_id = ? AND verdict = 'UNLOCKED'",
            (team["team"]["id"],),
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_cooldown_and_assignment_survive_app_restart(gate_client):
    client, clock = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    wrong = scan(members[1]).json()
    assert wrong["verdict"] == "WRONG_PARTICIPANT"

    database_path = client.app.state.database_path
    session_cookies = dict(members[2]["client"].cookies)
    clock.advance(90)
    restarted_app = create_app(
        database_path,
        secret_key=SECRET_KEY,
        gate_clock=clock,
        gate_device_selector=lambda candidates: candidates[0],
    )
    with TestClient(restarted_app) as restarted_client:
        participant = TestClient(restarted_app)
        participant.cookies.update(session_cookies)
        response = participant.post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": session_cookies["qrheist_csrf"]},
            json={
                "station_code": "STN-01",
                "device_reg_id": members[2]["device_reg_id"],
            },
        )
        assert response.json()["verdict"] == "COOLDOWN_ACTIVE"
        assert response.json()["cooldown_remaining_sec"] == 90
        persisted = gate_record(restarted_client, team["team"]["id"])
        assert persisted["assigned_device_reg_id"] == members[0]["device_reg_id"]
        assert persisted["redraw_count"] == 0


def test_admin_overrides_are_reasoned_and_audited_immutably(gate_client):
    client, _ = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    assert scan(members[1]).json()["verdict"] == "WRONG_PARTICIPANT"
    gate_id = gate_record(client, team["team"]["id"])["id"]
    headers = {"X-CSRF-Token": client.cookies["qrheist_csrf"]}

    missing_reason = client.post(
        f"/api/v1/admin/gates/{gate_id}/override",
        headers=headers,
        json={"action": "CLEAR_COOLDOWN"},
    )
    assert missing_reason.status_code == 422
    assert missing_reason.json()["error"]["code"] == "VALIDATION_ERROR"

    clear = client.post(
        f"/api/v1/admin/gates/{gate_id}/override",
        headers=headers,
        json={"action": "CLEAR_COOLDOWN", "reason": "Station checked by organiser"},
    )
    assert clear.status_code == 200
    assert clear.json()["gate_status"] == "LOCKED"
    assert scan(members[1]).json()["verdict"] == "WRONG_PARTICIPANT"

    reassign = client.post(
        f"/api/v1/admin/gates/{gate_id}/override",
        headers=headers,
        json={"action": "REASSIGN", "reason": "Participant phone was unavailable"},
    )
    assert reassign.status_code == 200
    reassigned = gate_record(client, team["team"]["id"])
    assert reassigned["status"] == "LOCKED"
    assert reassigned["assigned_device_reg_id"] != members[0]["device_reg_id"]

    force = client.post(
        f"/api/v1/admin/gates/{gate_id}/override",
        headers=headers,
        json={"action": "FORCE_UNLOCK", "reason": "Judge approved manual unlock"},
    )
    assert force.status_code == 200
    assert force.json()["gate_status"] == "UNLOCKED"

    connection = connect(client.app.state.database_path)
    try:
        audits = connection.execute(
            "SELECT action, reason FROM audit_events WHERE subject_id = ? ORDER BY id",
            (gate_id,),
        ).fetchall()
        assert [(row["action"], row["reason"]) for row in audits] == [
            ("GATE_CLEAR_COOLDOWN", "Station checked by organiser"),
            ("GATE_REASSIGN", "Participant phone was unavailable"),
            ("GATE_FORCE_UNLOCK", "Judge approved manual unlock"),
        ]
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE audit_events SET reason = 'changed' WHERE subject_id = ?",
                (gate_id,),
            )
    finally:
        connection.close()


def test_cooldown_expiry_needs_admin_when_no_unused_registered_device(gate_client):
    client, clock = gate_client
    setup_admin(client)
    team, members = provision_team(client, "Alpha", member_count=2)
    assert scan(members[1]).json()["verdict"] == "WRONG_PARTICIPANT"
    clock.advance(180)
    assert scan(members[0]).json()["verdict"] == "WRONG_PARTICIPANT"
    clock.advance(180)
    needs_admin = scan(members[0]).json()
    assert needs_admin["verdict"] == "NEEDS_ADMIN"
    assert needs_admin["gate_status"] == "NEEDS_ADMIN"
    assert members[0]["device_reg_id"] not in str(needs_admin)

    gate_id = gate_record(client, team["team"]["id"])["id"]
    recovery = client.post(
        f"/api/v1/admin/gates/{gate_id}/override",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"action": "REASSIGN", "reason": "Organiser reviewed the assigned slots"},
    )
    assert recovery.status_code == 200
    assert recovery.json()["gate_status"] == "LOCKED"
    assert gate_record(client, team["team"]["id"])["assigned_device_reg_id"] == members[0]["device_reg_id"]
