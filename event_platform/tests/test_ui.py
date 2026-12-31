from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import TEST_SECRET_KEY, create_team, join_participant, setup_admin


def test_ui_routes_serve_html_and_static_assets(tmp_path: Path):
    app = create_app(tmp_path / "test.sqlite3", secret_key=TEST_SECRET_KEY)
    with TestClient(app) as client:
        for route, marker in (
            ("/", "QR Heist x Tech Rush"),
            ("/admin", "Organiser Console"),
            ("/projector", "PROVISIONAL — CTF PENDING JUDGING"),
        ):
            res = client.get(route)
            assert res.status_code == 200
            assert marker in res.text

        css = client.get("/static/app.css")
        assert css.status_code == 200
        assert "#ffd600" in css.text  # matches Theme.Horoqih @color/yellow

        for js_name in ("app.js", "admin.js", "projector.js"):
            js = client.get(f"/static/{js_name}")
            assert js.status_code == 200
            assert "innerHTML" not in js.text  # XSS safety check


def test_ctf_and_judge_dirs_unreachable_via_static(tmp_path: Path):
    app = create_app(tmp_path / "test.sqlite3", secret_key=TEST_SECRET_KEY)
    with TestClient(app) as client:
        for bad in (
            "/static/../ctf_challenges/teams/alpha/crypto/judge/writeup.md",
            "/static/ctf_challenges/teams/alpha/crypto/manifest.yaml",
            "/static/judge/writeup.md",
            "/static/%2e%2e/schema.sql",
        ):
            res = client.get(bad)
            assert res.status_code in (400, 404)


def test_eight_session_ui_flow_qr_cooldown_wave_and_projector(tmp_path: Path):
    app = create_app(tmp_path / "test.sqlite3", secret_key=TEST_SECRET_KEY)
    with TestClient(app) as admin_client:
        setup_admin(admin_client)
        admin_csrf = {"X-CSRF-Token": admin_client.cookies["qrheist_csrf"]}

        alpha = create_team(admin_client, "Alpha")
        beta = create_team(admin_client, "Beta")

        # 8 distinct phone sessions (2 teams x 4 players)
        alpha_clients = []
        beta_clients = []
        for i in range(4):
            c_a = TestClient(app)
            r_a = join_participant(c_a, alpha["join_codes"][i]["join_code"], f"Alpha-{i+1}")
            assert r_a.status_code == 200
            alpha_clients.append((c_a, r_a.json()["device_reg_id"]))

            c_b = TestClient(app)
            r_b = join_participant(c_b, beta["join_codes"][i]["join_code"], f"Beta-{i+1}")
            assert r_b.status_code == 200
            beta_clients.append((c_b, r_b.json()["device_reg_id"]))

        # Shared static QR scan on STN-04 (crypto) for Alpha:
        # Either unlocks immediately or triggers COOLDOWN on wrong assigned player.
        verdicts = set()
        for c, dev_id in alpha_clients:
            csrf = {"X-CSRF-Token": c.cookies["qrheist_csrf"]}
            scan = c.post("/api/v1/qr/scan", headers=csrf, json={"station_code": "STN-04", "device_reg_id": dev_id})
            assert scan.status_code == 200
            verdicts.add(scan.json().get("verdict"))
        assert verdicts & {"UNLOCKED", "COOLDOWN_ACTIVE", "WRONG_PARTICIPANT", "ALREADY_UNLOCKED"}

        # Create & open a whole_team Tech Rush wave
        qid = next(iter(app.state.wave_service.questions.keys()))
        wave_res = admin_client.post(
            "/api/v1/admin/waves",
            headers=admin_csrf,
            json={"question_id": qid, "audience": "whole_team", "window_seconds": 60},
        )
        assert wave_res.status_code == 200
        wave_id = wave_res.json()["wave_id"]

        open_res = admin_client.post(f"/api/v1/admin/waves/{wave_id}/open", headers=admin_csrf)
        assert open_res.status_code == 200

        # Submit from one player in each team
        sub_a = alpha_clients[0][0].post(
            f"/api/v1/waves/{wave_id}/submit",
            headers={"X-CSRF-Token": alpha_clients[0][0].cookies["qrheist_csrf"]},
            json={"answer": "A", "idempotency_key": str(uuid.uuid4())},
        )
        assert sub_a.status_code == 200

        sub_b = beta_clients[0][0].post(
            f"/api/v1/waves/{wave_id}/submit",
            headers={"X-CSRF-Token": beta_clients[0][0].cookies["qrheist_csrf"]},
            json={"answer": "B", "idempotency_key": str(uuid.uuid4())},
        )
        assert sub_b.status_code == 200

        # Admin overview returns teams, participants, gates, waves, question_ids
        ov = admin_client.get("/api/v1/admin/overview")
        assert ov.status_code == 200
        ov_data = ov.json()
        assert len(ov_data["teams"]) == 2
        assert len(ov_data["participants"]) == 8
        assert len(ov_data["waves"]) == 1
        assert len(ov_data["question_ids"]) > 0

        # Projector scoreboard polls cleanly with zero private roster/answers
        proj = admin_client.get("/api/v1/scoreboard")
        assert proj.status_code == 200
        data = proj.json()
        assert data["board_status"] == "PROVISIONAL"
        assert len(data["standings"]) == 2
        assert "Alpha-1" not in str(data)
        assert "correct_answer" not in str(data)
