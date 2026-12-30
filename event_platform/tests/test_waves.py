import json
import random
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import create_app
from app.services.scoring import fast_answer_bonus, station_fast_answer_bonus
from app.services.waves import load_questions
from conftest import create_team, csrf_headers, join_participant, setup_admin

SECRET_KEY = "test-only-secret-key-with-at-least-32-bytes"
BASE_TIME = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
QUESTION_PATH = "layers-01"


class MutableClock:
    def __init__(self):
        self.value = BASE_TIME
        self.lock = threading.Lock()

    def __call__(self):
        with self.lock:
            return self.value

    def advance(self, seconds: int):
        with self.lock:
            self.value += timedelta(seconds=seconds)


@pytest.fixture
def wave_env(tmp_path):
    clock = MutableClock()
    app = create_app(
        tmp_path / "waves.sqlite3",
        secret_key=SECRET_KEY,
        gate_clock=clock,
        gate_device_selector=lambda candidates: candidates[0],
        wave_clock=clock,
        wave_rng=random.Random(23),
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


def create_wave(client, question_id=QUESTION_PATH, audience="selected_participant", window_seconds=30):
    response = client.post(
        "/api/v1/admin/waves",
        headers=csrf_headers(client),
        json={
            "question_id": question_id,
            "audience": audience,
            "window_seconds": window_seconds,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["wave_id"]


def open_wave(client, wave_id):
    response = client.post(
        f"/api/v1/admin/waves/{wave_id}/open",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def wave_state(member):
    return member["client"].get("/api/v1/me/state")


def submit_wave(member, wave_id, answer=None, idempotency_key=None):
    participant = member["client"]
    if answer is None:
        answer = load_questions()[QUESTION_PATH]["correct_option"]
    return participant.post(
        f"/api/v1/waves/{wave_id}/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={
            "answer": answer,
            "idempotency_key": str(idempotency_key or uuid.uuid4()),
        },
    )


def ledger_rows(client, *, team_id=None, source_type=None, source_id=None):
    connection = connect(client.app.state.database_path)
    try:
        query = "SELECT * FROM score_ledger WHERE 1 = 1"
        values = []
        if team_id:
            query += " AND team_id = ?"
            values.append(team_id)
        if source_type:
            query += " AND source_type = ?"
            values.append(source_type)
        if source_id:
            query += " AND source_id = ?"
            values.append(source_id)
        return [dict(row) for row in connection.execute(query, values).fetchall()]
    finally:
        connection.close()


def assignment_for(client, wave_id, team_id):
    connection = connect(client.app.state.database_path)
    try:
        row = connection.execute(
            """
            SELECT participant_id FROM wave_assignments
            WHERE wave_id = ? AND team_id = ? AND is_current = 1
            """,
            (wave_id, team_id),
        ).fetchone()
        return row["participant_id"] if row else None
    finally:
        connection.close()


def test_question_pack_is_mcq_only_and_rejects_bad_option_keys(tmp_path):
    questions = load_questions()
    assert len(questions) == 12
    assert sum(question["topic"] == "Blockchain Layers" for question in questions.values()) >= 4
    assert sum(question.get("station_code") is not None for question in questions.values()) == 4
    assert {
        option: sum(question["correct_option"] == option for question in questions.values())
        for option in ("A", "B", "C", "D")
    } == {"A": 3, "B": 3, "C": 3, "D": 3}
    assert {
        question["station_code"]: question_id
        for question_id, question in questions.items()
        if question.get("station_code")
    } == {
        "STN-01": "layers-01",
        "STN-02": "cyber-01",
        "STN-03": "iot-01",
        "STN-04": "renewables-01",
    }
    for question in questions.values():
        assert set(question["options"]) == {"A", "B", "C", "D"}
        assert question["correct_option"] in question["options"]
        assert not any(isinstance(option, (dict, list)) for option in question["options"].values())

    malformed = tmp_path / "invalid.json"
    bad_question = dict(next(iter(questions.values())))
    bad_question["options"] = {"A": "a", "B": "b", "C": "c", "E": "e"}
    malformed.write_text(json.dumps([bad_question]), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly four"):
        load_questions(malformed)


def test_qr_unlock_surfaces_station_mcq_and_submission_scores_atomically(wave_env):
    client, _ = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    participant = members[0]["client"]

    locked = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
    )
    assert locked.status_code == 403
    assert locked.json()["error"]["code"] == "STATION_LOCKED"

    gate_scan = participant.post(
        "/api/v1/qr/scan",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"station_code": "STN-01", "device_reg_id": members[0]["device_reg_id"]},
    )
    assert gate_scan.json()["verdict"] == "UNLOCKED"

    state = participant.get("/api/v1/me/state").json()
    station = next(item for item in state["stations"] if item["station_code"] == "STN-01")
    assert station["quiz"]["question"]["id"] == "layers-01"
    assert "correct_option" not in station["quiz"]["question"]
    assert "explanation" not in station["quiz"]["question"]
    assert station["quiz"]["reveal"] is None

    idempotency_key = str(uuid.uuid4())
    submitted = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"answer": "A", "idempotency_key": idempotency_key},
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "SUBMITTED"
    retried = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"answer": "A", "idempotency_key": idempotency_key},
    )
    assert retried.json() == submitted.json()
    assert sum(row["delta"] for row in ledger_rows(client, team_id=team["team"]["id"])) == 180
    after_solve = participant.get("/api/v1/me/state").json()
    solved_quiz = next(item for item in after_solve["stations"] if item["station_code"] == "STN-01")["quiz"]
    assert solved_quiz["status"] == "SOLVED"
    assert solved_quiz["reveal"]["correct_option"] == "A"
    assert "correct_option" in solved_quiz["question"]
    assert sum(1 for row in ledger_rows(client, team_id=team["team"]["id"]) if row["reason"] == "FIRST_BLOOD_BONUS") == 1


def test_participant_submission_routes_are_rate_limited_per_session(wave_env):
    client, _ = wave_env
    setup_admin(client)
    _, members = provision_team(client, "Alpha")
    client.app.state.rate_limiter.configure(participant_submission_limit=1)

    wave_id = create_wave(client, audience="whole_team")
    open_wave(client, wave_id)
    participant = members[0]["client"]
    missing_wave_csrf = participant.post(
        f"/api/v1/waves/{wave_id}/submit",
        json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
    )
    assert missing_wave_csrf.status_code == 403
    assert missing_wave_csrf.json()["error"]["code"] == "CSRF_FAILED"
    first_wave_submission = submit_wave(members[0], wave_id)
    assert first_wave_submission.status_code == 200
    limited_wave_submission = submit_wave(members[0], wave_id)
    assert limited_wave_submission.status_code == 429
    assert limited_wave_submission.json()["error"]["code"] == "RATE_LIMITED"

    scan = participant.post(
        "/api/v1/qr/scan",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={
            "station_code": "STN-01",
            "device_reg_id": members[0]["device_reg_id"],
        },
    )
    assert scan.json()["verdict"] == "UNLOCKED"
    client.app.state.rate_limiter.reset()
    missing_station_csrf = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
    )
    assert missing_station_csrf.status_code == 403
    assert missing_station_csrf.json()["error"]["code"] == "CSRF_FAILED"
    first_station_submission = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
    )
    assert first_station_submission.status_code == 200
    limited_station_submission = participant.post(
        "/api/v1/stations/STN-01/quiz/submit",
        headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
        json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
    )
    assert limited_station_submission.status_code == 429
    assert limited_station_submission.json()["error"]["code"] == "RATE_LIMITED"


def test_wave_selected_privacy_rejects_non_selected_and_reveals_only_after_close(wave_env):
    client, clock = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    wave_id = create_wave(client)
    open_wave(client, wave_id)

    states = [wave_state(member).json()["active_wave"] for member in members]
    assigned_index = next(index for index, state in enumerate(states) if state["role_for_me"] == "ASSIGNED")
    selected = members[assigned_index]
    waiting = members[(assigned_index + 1) % len(members)]
    waiting_state = wave_state(waiting).json()["active_wave"]
    assert waiting_state["role_for_me"] == "WAITING_ON_TEAMMATE"
    assert waiting_state["question"] is None
    assert waiting_state["reveal"] is None
    not_selected = submit_wave(waiting, wave_id)
    assert not_selected.json()["status"] == "NOT_SELECTED"

    assigned_state = wave_state(selected).json()["active_wave"]
    assert assigned_state["question"]["type"] == "mcq"
    assert "correct_option" not in assigned_state["question"]
    assert "explanation" not in assigned_state["question"]
    assert assigned_state["reveal"] is None
    too_early = client.post(
        f"/api/v1/admin/waves/{wave_id}/reveal",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    assert too_early.status_code == 409

    assert submit_wave(selected, wave_id, answer="A").json()["status"] == "SUBMITTED"
    assert wave_state(selected).json()["active_wave"]["reveal"] is None
    clock.advance(30)
    late_state = wave_state(selected).json()["active_wave"]
    assert late_state["status"] == "CLOSED"
    assert late_state["reveal"] is None
    waiting_closed_state = wave_state(waiting).json()["active_wave"]
    assert waiting_closed_state["question"] is None
    assert waiting_closed_state["reveal"] is None
    revealed = client.post(
        f"/api/v1/admin/waves/{wave_id}/reveal",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    assert revealed.status_code == 200
    reveal_state = wave_state(selected).json()["active_wave"]
    assert reveal_state["question"]["correct_option"] == "A"
    assert reveal_state["reveal"]["correct_option"] == "A"
    assert "Layer 0 describes foundational network" in reveal_state["reveal"]["explanation"]
    waiting_revealed_state = wave_state(waiting).json()["active_wave"]
    assert waiting_revealed_state["question"]["correct_option"] == "A"
    assert waiting_revealed_state["reveal"]["correct_option"] == "A"
    assert waiting_revealed_state["reveal"]["explanation"] == reveal_state["reveal"]["explanation"]


def test_whole_team_wave_uniqueness_and_idempotency_retry(wave_env):
    client, _ = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    wave_id = create_wave(client, audience="whole_team")
    open_wave(client, wave_id)
    idempotency_key = str(uuid.uuid4())

    first = submit_wave(members[0], wave_id, "A", idempotency_key)
    assert first.json()["status"] == "SUBMITTED"
    retry = submit_wave(members[0], wave_id, "A", idempotency_key)
    assert retry.json() == first.json()
    second_phone = submit_wave(members[1], wave_id, "A")
    assert second_phone.json()["status"] == "ALREADY_SUBMITTED"
    assert sum(row["delta"] for row in ledger_rows(client, team_id=team["team"]["id"])) == 180


def test_late_wave_submission_is_not_scored(wave_env):
    client, clock = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    wave_id = create_wave(client, audience="whole_team", window_seconds=10)
    open_wave(client, wave_id)
    clock.advance(10)

    late = submit_wave(members[0], wave_id, "A")
    assert late.json()["status"] == "LATE"
    assert ledger_rows(client, team_id=team["team"]["id"]) == []


def test_fast_answer_bonus_tiers_and_wrong_answer_awards_zero(wave_env):
    client, clock = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    assert fast_answer_bonus(BASE_TIME + timedelta(seconds=9), BASE_TIME, 30, (30, 15)) == 30
    assert fast_answer_bonus(BASE_TIME + timedelta(seconds=10), BASE_TIME, 30, (30, 15)) == 15
    assert fast_answer_bonus(BASE_TIME + timedelta(seconds=20), BASE_TIME, 30, (30, 15)) == 0
    assert station_fast_answer_bonus(BASE_TIME + timedelta(seconds=60), BASE_TIME, (30, 15)) == 30
    assert station_fast_answer_bonus(BASE_TIME + timedelta(seconds=61), BASE_TIME, (30, 15)) == 15
    assert station_fast_answer_bonus(BASE_TIME + timedelta(seconds=121), BASE_TIME, (30, 15)) == 0

    fast_wave = create_wave(client, audience="whole_team", window_seconds=30)
    open_wave(client, fast_wave)
    assert submit_wave(members[0], fast_wave, "A").json()["status"] == "SUBMITTED"
    fast_entries = ledger_rows(client, team_id=team["team"]["id"], source_id=fast_wave)
    assert {row["reason"]: row["delta"] for row in fast_entries} == {
        "BASE": 100,
        "FAST_ANSWER_BONUS": 30,
        "FIRST_BLOOD_BONUS": 50,
    }

    client.post(
        f"/api/v1/admin/waves/{fast_wave}/close",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    clock.advance(1)
    wrong_wave = create_wave(client, audience="whole_team")
    open_wave(client, wrong_wave)
    assert submit_wave(members[1], wrong_wave, "D").json()["status"] == "SUBMITTED"
    assert ledger_rows(client, team_id=team["team"]["id"], source_id=wrong_wave) == []


def test_shuffle_bag_avoids_consecutive_repeats_and_redraw_excludes_absent_player(wave_env):
    client, _ = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    first_wave = create_wave(client)
    open_wave(client, first_wave)
    first_selected = assignment_for(client, first_wave, team["team"]["id"])
    client.post(
        f"/api/v1/admin/waves/{first_wave}/close",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )

    second_wave = create_wave(client)
    open_wave(client, second_wave)
    second_selected = assignment_for(client, second_wave, team["team"]["id"])
    assert second_selected != first_selected

    selected_member = next(member for member in members if member["participant_id"] == second_selected)
    availability = client.post(
        f"/api/v1/admin/participants/{second_selected}/availability",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"available": False, "reset_session": False, "reason": "Player is away"},
    )
    assert availability.status_code == 200
    redraw = client.post(
        f"/api/v1/admin/waves/{second_wave}/redraw",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"team_id": team["team"]["id"], "reason": "Replace absent player"},
    )
    assert redraw.status_code == 200
    new_selected = assignment_for(client, second_wave, team["team"]["id"])
    assert new_selected != second_selected
    connection = connect(client.app.state.database_path)
    try:
        participant = connection.execute(
            "SELECT available FROM participants WHERE id = ?",
            (new_selected,),
        ).fetchone()
        audit = connection.execute(
            "SELECT reason FROM audit_events WHERE action = 'WAVE_REDRAW' AND subject_id = ?",
            (f"{second_wave}:{team['team']['id']}",),
        ).fetchone()
        assert participant["available"] == 1
        assert audit["reason"] == "Replace absent player"
    finally:
        connection.close()
    assert selected_member["participant_id"] == second_selected


def test_first_blood_is_atomic_for_concurrent_correct_whole_team_submissions(wave_env):
    client, _ = wave_env
    setup_admin(client)
    alpha, alpha_members = provision_team(client, "Alpha")
    beta, beta_members = provision_team(client, "Beta")
    wave_id = create_wave(client, audience="whole_team")
    open_wave(client, wave_id)
    barrier = threading.Barrier(2)

    def submit(member):
        participant = member["client"]
        key = str(uuid.uuid4())
        barrier.wait()
        return participant.post(
            f"/api/v1/waves/{wave_id}/submit",
            headers={"X-CSRF-Token": participant.cookies["qrheist_csrf"]},
            json={"answer": "A", "idempotency_key": key},
        ).json()["status"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(submit, [alpha_members[0], beta_members[0]]))
    assert results == ["SUBMITTED", "SUBMITTED"]
    alpha_first_blood = sum(
        row["delta"] for row in ledger_rows(client, team_id=alpha["team"]["id"], source_id=wave_id)
        if row["reason"] == "FIRST_BLOOD_BONUS"
    )
    beta_first_blood = sum(
        row["delta"] for row in ledger_rows(client, team_id=beta["team"]["id"], source_id=wave_id)
        if row["reason"] == "FIRST_BLOOD_BONUS"
    )
    assert sorted((alpha_first_blood, beta_first_blood)) == [0, 50]
    connection = connect(client.app.state.database_path)
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM first_blood_awards WHERE source_type = 'WAVE' AND source_id = ?",
            (wave_id,),
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_score_adjustment_and_provisional_public_scoreboard(wave_env):
    client, _ = wave_env
    setup_admin(client)
    team, members = provision_team(client, "Alpha")
    adjust = client.post(
        "/api/v1/admin/scores/adjust",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"team_id": team["team"]["id"], "delta": -10, "reason": "Corrected test entry"},
    )
    assert adjust.status_code == 200
    assert adjust.json()["live_points"] == -10
    assert ledger_rows(client, team_id=team["team"]["id"])[0]["reason"] == "ADMIN_ADJUST"

    event_state = client.post(
        "/api/v1/admin/event/state",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"state": "LIVE", "reason": "Dry run started"},
    )
    assert event_state.status_code == 200
    scoreboard = client.get("/api/v1/scoreboard")
    assert scoreboard.status_code == 200
    payload = scoreboard.json()
    assert payload["board_status"] == "PROVISIONAL"
    assert payload["event_state"] == "LIVE"
    assert payload["standings"][0]["team_alias"] == "Alpha"
    assert payload["standings"][0]["live_points"] == -10
    assert payload["standings"][0]["ctf_status"] == "PENDING_JUDGING"
    assert payload["standings"][0]["first_blood_count"] == 0
    assert "participants" not in scoreboard.text
    assert members[0]["participant_id"] not in scoreboard.text


def test_state_etag_supports_conditional_polling(wave_env):
    client, clock = wave_env
    setup_admin(client)
    _, members = provision_team(client, "Alpha")
    first = wave_state(members[0])
    assert first.status_code == 200
    assert first.headers.get("etag")
    assert first.json()["server_time"] == "2026-12-30T10:00:00Z"

    clock.advance(5)
    cached = members[0]["client"].get(
        "/api/v1/me/state",
        headers={"If-None-Match": first.headers["etag"]},
    )
    assert cached.status_code == 304
    assert cached.headers["etag"] == first.headers["etag"]


def test_admin_wave_open_close_reveal_and_invalid_answer_contract(wave_env):
    client, _ = wave_env
    setup_admin(client)
    invalid_wave = client.post(
        "/api/v1/admin/waves",
        headers=csrf_headers(client),
        json={"question_id": "not-a-reviewed-question"},
    )
    assert invalid_wave.status_code == 422
    assert invalid_wave.json()["error"]["code"] == "VALIDATION_ERROR"

    _, members = provision_team(client, "Alpha")
    wave_id = create_wave(client, audience="whole_team")
    assert open_wave(client, wave_id)["status"] == "OPEN"
    invalid_answer = submit_wave(members[0], wave_id, answer="E")
    assert invalid_answer.status_code == 422
    assert invalid_answer.json()["error"]["code"] == "VALIDATION_ERROR"
    closed = client.post(
        f"/api/v1/admin/waves/{wave_id}/close",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    assert closed.json()["status"] == "CLOSED"
    revealed = client.post(
        f"/api/v1/admin/waves/{wave_id}/reveal",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    assert revealed.json()["status"] == "REVEALED"
    assert wave_state(members[0]).json()["active_wave"]["status"] == "REVEALED"
