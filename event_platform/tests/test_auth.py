from conftest import create_team, csrf_headers, join_participant, setup_admin
from app.db import connect
from app.main import create_app
from app.security import SlidingWindowRateLimiter, token_hash
from fastapi.testclient import TestClient


ADMIN_PASSWORD = "a-strong-password-123"
TEST_SECRET_KEY = "test-only-secret-key-with-at-least-32-bytes"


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
    assert any("qrheist_admin=" in item and "max-age=21600" in item.lower() for item in set_cookies)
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
    connection = connect(client.app.state.database_path)
    try:
        stored_hashes = {
            row["code_hash"]
            for row in connection.execute("SELECT code_hash FROM join_codes").fetchall()
        }
        assert token_hash(team["join_codes"][0]["join_code"], TEST_SECRET_KEY) in stored_hashes
        assert team["join_codes"][0]["join_code"] not in stored_hashes
    finally:
        connection.close()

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
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}

    connection = connect(client.app.state.database_path)
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        connection.close()


def test_admin_login_rate_limit_by_ip_and_username(client):
    limiter = client.app.state.rate_limiter
    limiter.configure(admin_ip_limit=2, admin_username_limit=10, join_ip_limit=100)
    for username in ("first-user", "second-user"):
        response = client.post(
            "/api/v1/admin/login",
            headers=csrf_headers(client),
            json={"username": username, "password": ADMIN_PASSWORD},
        )
        assert response.status_code == 401

    limited_by_ip = client.post(
        "/api/v1/admin/login",
        headers=csrf_headers(client),
        json={"username": "third-user", "password": ADMIN_PASSWORD},
    )
    assert limited_by_ip.status_code == 429
    assert limited_by_ip.json()["error"]["code"] == "RATE_LIMITED"

    limiter.configure(admin_ip_limit=10, admin_username_limit=2)
    for port in (50101, 50102):
        separate_ip = client.__class__(client.app, client=("198.51.100.10", port))
        with separate_ip:
            response = separate_ip.post(
                "/api/v1/admin/login",
                headers=csrf_headers(separate_ip),
                json={"username": "shared-user", "password": ADMIN_PASSWORD},
            )
            assert response.status_code == 401

    third_ip = client.__class__(client.app, client=("198.51.100.11", 50103))
    with third_ip:
        limited_by_username = third_ip.post(
            "/api/v1/admin/login",
            headers=csrf_headers(third_ip),
            json={"username": "shared-user", "password": ADMIN_PASSWORD},
        )
    assert limited_by_username.status_code == 429
    assert limited_by_username.json()["error"]["code"] == "RATE_LIMITED"


def test_join_rate_limit_by_ip(client):
    client.app.state.rate_limiter.configure(join_ip_limit=2)
    headers = csrf_headers(client)
    for _ in range(2):
        response = client.post(
            "/api/v1/auth/join",
            headers=headers,
            json={"join_code": "ABCD-EFGH", "display_name": "Asha"},
        )
        assert response.status_code == 401

    limited = client.post(
        "/api/v1/auth/join",
        headers=headers,
        json={"join_code": "ABCD-EFGH", "display_name": "Asha"},
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"


def test_participant_request_updates_last_seen_at(client):
    setup_admin(client)
    team = create_team(client, "Alpha")
    participant = team["join_codes"][0]
    assert join_participant(client, participant["join_code"], "Asha").status_code == 200

    connection = connect(client.app.state.database_path)
    try:
        old_timestamp = "2000-01-01T00:00:00Z"
        connection.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE participant_id = ?",
            (old_timestamp, participant["participant_id"]),
        )
    finally:
        connection.close()

    assert client.get("/api/v1/me/state").status_code == 200
    connection = connect(client.app.state.database_path)
    try:
        updated = connection.execute(
            "SELECT last_seen_at FROM sessions WHERE participant_id = ?",
            (participant["participant_id"],),
        ).fetchone()["last_seen_at"]
        assert updated != old_timestamp
        assert updated > old_timestamp
    finally:
        connection.close()


def test_session_lifetime_is_configurable_and_session_token_uses_hmac(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_TTL_SECONDS", "900")
    app = create_app(
        tmp_path / "configured.sqlite3",
        secret_key=TEST_SECRET_KEY,
    )
    with TestClient(app) as configured_client:
        setup_response = configured_client.post(
            "/api/v1/admin/setup",
            headers=csrf_headers(configured_client),
            json={"username": "organiser", "password": ADMIN_PASSWORD},
        )
        assert setup_response.status_code == 200
        assert any(
            "qrheist_admin=" in item and "max-age=900" in item.lower()
            for item in setup_response.headers.get_list("set-cookie")
        )

        connection = connect(app.state.database_path)
        try:
            stored_hash = connection.execute(
                "SELECT token_hash FROM sessions WHERE role = 'admin'"
            ).fetchone()["token_hash"]
            assert stored_hash == token_hash(
                configured_client.cookies["qrheist_admin"],
                TEST_SECRET_KEY,
            )
        finally:
            connection.close()


def test_rate_limiter_prunes_expired_buckets_and_caps_bucket_count():
    current_time = [0.0]
    limiter = SlidingWindowRateLimiter(
        window_seconds=10,
        join_ip_limit=2,
        max_buckets=2,
        clock=lambda: current_time[0],
    )

    assert limiter.allow_join("192.0.2.1")
    assert limiter.allow_join("192.0.2.2")
    assert len(limiter._attempts) == 2

    current_time[0] = 10.0
    assert limiter.allow_join("192.0.2.3")
    assert len(limiter._attempts) == 1
    assert ("join_ip", "192.0.2.1") not in limiter._attempts
    assert ("join_ip", "192.0.2.2") not in limiter._attempts

    assert limiter.allow_join("192.0.2.4")
    assert limiter.allow_join("192.0.2.5")
    assert len(limiter._attempts) == limiter.max_buckets

    assert limiter.allow_join("192.0.2.6")
    assert len(limiter._attempts) == limiter.max_buckets
    assert ("join_ip", "192.0.2.3") not in limiter._attempts
