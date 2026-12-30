from conftest import create_team, csrf_headers, join_participant, setup_admin


ADMIN_PASSWORD = "a-strong-password-123"


def test_admin_first_run_setup_and_login(client):
    setup_response = client.get("/api/v1/auth/csrf")
    setup = client.post(
        "/api/v1/admin/setup",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"username": "organiser", "password": ADMIN_PASSWORD},
    )
    assert setup_response.status_code == 204
    assert setup.status_code == 200
    assert client.cookies.get("qrheist_admin")
    assert client.cookies.get("qrheist_csrf")
    set_cookies = setup.headers.get_list("set-cookie")
    assert any("qrheist_admin=" in item and "httponly" in item.lower() for item in set_cookies)
    assert any("qrheist_csrf=" in item and "httponly" not in item.lower() for item in set_cookies)

    response = client.post(
        "/api/v1/admin/setup",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        json={"username": "second", "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ADMIN_ALREADY_CONFIGURED"

    client.post(
        "/api/v1/admin/logout",
        headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
    )
    headers = csrf_headers(client)
    response = client.post(
        "/api/v1/admin/login",
        headers=headers,
        json={"username": "organiser", "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 200
    assert client.cookies.get("qrheist_admin")
    assert "password" not in response.text


def test_join_creates_four_slots_and_fifth_player_gets_team_full(client):
    setup_admin(client)
    team = create_team(client, "Alpha")
    assert len(team["join_codes"]) == 4
    assert team["team"]["slug"] == "alpha"

    for index, item in enumerate(team["join_codes"], start=1):
        response = join_participant(client, item["join_code"], f"Player {index}")
        assert response.status_code == 200
        client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": client.cookies["qrheist_csrf"]},
        )

    fifth = join_participant(client, team["join_codes"][0]["join_code"], "Player 5")
    assert fifth.status_code == 409
    assert fifth.json()["error"]["code"] == "TEAM_FULL"


def test_mutating_request_requires_csrf(client):
    csrf_headers(client)
    response = client.post(
        "/api/v1/admin/setup",
        json={"username": "organiser", "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_FAILED"


def test_participant_identity_is_derived_from_session(client):
    setup_admin(client)
    team = create_team(client, "Alpha")
    join_code = team["join_codes"][0]["join_code"]
    response = join_participant(client, join_code, "Asha")
    assert response.status_code == 200

    state = client.get("/api/v1/me/state", params={"team_id": "forged-team"}).json()
    assert state["team"]["id"] == team["team"]["id"]
    assert state["participant"]["id"] == team["join_codes"][0]["participant_id"]
    assert state["participant"]["device_reg_id"] == response.json()["device_reg_id"]


def test_slot_recovery_revokes_old_session_and_issues_fresh_code(client):
    setup_admin(client)
    team = create_team(client, "Alpha")
    first_slot = team["join_codes"][0]
    participant_client = client.__class__(client.app)
    joined = join_participant(participant_client, first_slot["join_code"], "Asha")
    assert joined.status_code == 200
    participant_id = first_slot["participant_id"]

    headers = {"X-CSRF-Token": client.cookies["qrheist_csrf"]}
    recovery = client.post(
        f"/api/v1/admin/participants/{participant_id}/availability",
        headers=headers,
        json={"available": True, "reset_session": True, "reason": "Phone battery failed"},
    )
    assert recovery.status_code == 200
    new_code = recovery.json()["join_code"]

    stale_state = participant_client.get("/api/v1/me/state")
    assert stale_state.status_code == 401
    assert new_code != first_slot["join_code"]

    recovered_client = client.__class__(client.app)
    recovered = join_participant(recovered_client, new_code, "Asha")
    assert recovered.status_code == 200
    assert recovered.json()["device_reg_id"] != joined.json()["device_reg_id"]


def test_participant_sessions_are_isolated_between_teams(client):
    setup_admin(client)
    alpha = create_team(client, "Alpha")
    beta = create_team(client, "Beta")

    alpha_client = client.__class__(client.app)
    beta_client = client.__class__(client.app)
    assert join_participant(alpha_client, alpha["join_codes"][0]["join_code"], "Asha").status_code == 200
    assert join_participant(beta_client, beta["join_codes"][0]["join_code"], "Bo").status_code == 200

    alpha_state = alpha_client.get("/api/v1/me/state").json()
    beta_state = beta_client.get("/api/v1/me/state").json()
    assert alpha_state["team"]["id"] == alpha["team"]["id"]
    assert beta_state["team"]["id"] == beta["team"]["id"]
    assert alpha_state["team"]["id"] != beta_state["team"]["id"]
    assert alpha_state["participant"]["id"] != beta_state["participant"]["id"]


def test_health_endpoint(client):
    from app.db import connect

    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}

    connection = connect(client.app.state.database_path)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        connection.close()
