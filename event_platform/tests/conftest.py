import pytest
from fastapi.testclient import TestClient

from app.main import create_app

TEST_SECRET_KEY = "test-only-secret-key-with-at-least-32-bytes"


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "test.sqlite3", secret_key=TEST_SECRET_KEY)
    with TestClient(app) as test_client:
        yield test_client


def csrf_headers(client):
    response = client.get("/api/v1/auth/csrf")
    assert response.status_code == 204
    return {"X-CSRF-Token": client.cookies["qrheist_csrf"]}


def setup_admin(client):
    headers = csrf_headers(client)
    response = client.post(
        "/api/v1/admin/setup",
        headers=headers,
        json={"username": "organiser", "password": "a-strong-password-123"},
    )
    assert response.status_code == 200
    return response.json()


def create_team(client, alias):
    headers = {"X-CSRF-Token": client.cookies["qrheist_csrf"]}
    response = client.post(
        "/api/v1/admin/teams",
        headers=headers,
        json={"alias": alias},
    )
    assert response.status_code == 200
    return response.json()


def join_participant(client, join_code, display_name):
    headers = csrf_headers(client)
    return client.post(
        "/api/v1/auth/join",
        headers=headers,
        json={"join_code": join_code, "display_name": display_name},
    )
