from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.challenges import (
    DEFAULT_CTF_BASE_DIR,
    PackValidationError,
    validate_ctf_pack,
)
from app.services.tooling import ToolingError, build_docker_command, run_offline_tool
from tests.conftest import TEST_SECRET_KEY, create_team, csrf_headers, join_participant, setup_admin


def _unlock_station(db_path: Path, team_id: str, station_code: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO team_station_gates(id, team_id, station_code, status, created_at, updated_at)
            VALUES (?, ?, ?, 'UNLOCKED', '2026-12-31T00:00:00Z', '2026-12-31T00:00:00Z')
            ON CONFLICT(team_id, station_code) DO UPDATE SET status = 'UNLOCKED'
            """,
            (f"g_{team_id}_{station_code}", team_id, station_code),
        )
        conn.commit()
    finally:
        conn.close()


def test_seeded_ctf_pack_validates_and_enforces_max_4():
    manifests = validate_ctf_pack(DEFAULT_CTF_BASE_DIR)
    assert set(manifests.keys()) == {"alpha", "beta"}
    for team in ("alpha", "beta"):
        assert set(manifests[team].keys()) == {"web", "pwn", "stego", "crypto"}
        assert len(manifests[team]) == 4


def test_pack_validator_rejects_extra_category(tmp_path: Path):
    team_dir = tmp_path / "teams" / "alpha"
    for cat in ("web", "pwn", "stego", "crypto", "misc"):
        (team_dir / cat / "participant").mkdir(parents=True)
        (team_dir / cat / "judge").mkdir(parents=True)
    with pytest.raises(PackValidationError, match="max allowed is 4"):
        validate_ctf_pack(tmp_path)


def test_db_enforces_unique_team_category(tmp_path: Path):
    db_path = tmp_path / "test.sqlite3"
    app = create_app(db_path, secret_key=TEST_SECRET_KEY)
    with TestClient(app) as client:
        setup_admin(client)
        team = create_team(client, "Alpha")
        team_id = team["team"]["id"]

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO ctf_challenges(id, team_id, category, version, max_marks, review_status, manifest_path, created_at) "
            "VALUES ('c1', ?, 'web', '1.0', 100, 'approved', 'm1', '2026-12-31T00:00:00Z')",
            (team_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ctf_challenges(id, team_id, category, version, max_marks, review_status, manifest_path, created_at) "
                "VALUES ('c2', ?, 'web', '1.0', 100, 'approved', 'm2', '2026-12-31T00:00:00Z')",
                (team_id,),
            )
    finally:
        conn.close()


def test_ctf_endpoints_gate_traversal_isolation_and_submit(tmp_path: Path):
    db_path = tmp_path / "test.sqlite3"
    app = create_app(db_path, secret_key=TEST_SECRET_KEY)
    with TestClient(app) as admin_client:
        setup_admin(admin_client)
        alpha = create_team(admin_client, "Alpha")
        beta = create_team(admin_client, "Beta")

        alpha_client = TestClient(app)
        join_participant(alpha_client, alpha["join_codes"][0]["join_code"], "Alice")

        # Locked station returns 403
        res = alpha_client.get("/api/v1/ctf/crypto/brief")
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "STATION_LOCKED"

        # Unlock crypto (STN-04) for alpha
        _unlock_station(db_path, alpha["team"]["id"], "STN-04")
        brief = alpha_client.get("/api/v1/ctf/crypto/brief")
        assert brief.status_code == 200
        assert brief.json()["team_slug"] == "alpha"
        assert "cipher.txt" in brief.json()["files"]

        # Safe artifact download succeeds
        dl = alpha_client.get("/api/v1/ctf/crypto/files/cipher.txt")
        assert dl.status_code == 200
        assert len(dl.content) > 0

        # Path traversal and judge/ access blocked
        for bad in ("..%2Fjudge%2Fwriteup.md", "judge", "..\\manifest.yaml"):
            bad_res = alpha_client.get(f"/api/v1/ctf/crypto/files/{bad}")
            assert bad_res.status_code in (400, 404)

        # Cross-team isolation: beta cannot read alpha's unlocked station or files
        beta_client = TestClient(app)
        join_participant(beta_client, beta["join_codes"][0]["join_code"], "Bob")
        assert beta_client.get("/api/v1/ctf/crypto/brief").status_code == 403
        _unlock_station(db_path, beta["team"]["id"], "STN-04")
        beta_dl = beta_client.get("/api/v1/ctf/crypto/files/cipher.txt")
        assert beta_dl.status_code == 200
        assert beta_dl.content != dl.content  # distinct per-team artifacts

        # Submit returns RECORDED_PENDING_JUDGING and is idempotent
        csrf = {"X-CSRF-Token": alpha_client.cookies["qrheist_csrf"]}
        sub1 = alpha_client.post(
            "/api/v1/ctf/crypto/submit",
            headers=csrf,
            json={"flag_or_note": "FLAG{ALPHA_CRYPTO_CHAIN}", "idempotency_key": "idem-alpha-crypto-1"},
        )
        assert sub1.status_code == 200
        assert sub1.json()["status"] == "RECORDED_PENDING_JUDGING"
        assert sub1.json()["idempotent_replay"] is False

        sub2 = alpha_client.post(
            "/api/v1/ctf/crypto/submit",
            headers=csrf,
            json={"flag_or_note": "FLAG{ALPHA_CRYPTO_CHAIN}", "idempotency_key": "idem-alpha-crypto-1"},
        )
        assert sub2.status_code == 200
        assert sub2.json()["idempotent_replay"] is True
        assert sub2.json()["submission_id"] == sub1.json()["submission_id"]


def test_docker_wrapper_security_and_fallback():
    cmd = build_docker_command(DEFAULT_CTF_BASE_DIR, "alpha", "crypto", "sha256sum", ["participant/cipher.txt"])
    assert "--network" in cmd and "none" in cmd
    assert "--read-only" in cmd
    assert "--user" in cmd
    assert any(part.endswith("ctf_challenges\\teams\\alpha\\crypto:/workspace:ro") or part.endswith("ctf_challenges/teams/alpha/crypto:/workspace:ro") for part in cmd)

    with pytest.raises(ToolingError, match="not allowlisted"):
        build_docker_command(DEFAULT_CTF_BASE_DIR, "alpha", "crypto", "sh", ["-c", "id"])

    with pytest.raises(ToolingError, match="traversal"):
        build_docker_command(DEFAULT_CTF_BASE_DIR, "alpha", "crypto", "cat", ["../beta/crypto/manifest.yaml"])

    with patch("app.services.tooling._docker_image_available", return_value=False):
        result = run_offline_tool(DEFAULT_CTF_BASE_DIR, "alpha", "crypto", "sha256sum", ["participant/cipher.txt"])
        assert result.status == "TOOL_UNAVAILABLE"


def test_admin_judge_marks_csv_import_finalise_and_export(tmp_path: Path):
    db_path = tmp_path / "test.sqlite3"
    app = create_app(db_path, secret_key=TEST_SECRET_KEY)
    with TestClient(app) as client:
        setup_admin(client)
        create_team(client, "Alpha")
        create_team(client, "Beta")
        csrf = {"X-CSRF-Token": client.cookies["qrheist_csrf"]}

        # Before finalise: PROVISIONAL
        sb_before = client.get("/api/v1/scoreboard")
        assert sb_before.status_code == 200
        assert sb_before.json()["board_status"] == "PROVISIONAL"

        # Single judge mark entry
        m1 = client.post(
            "/api/v1/admin/ctf/judge-marks",
            headers=csrf,
            json={"team_slug": "alpha", "category": "crypto", "marks": 85, "max_marks": 100, "judge_notes": "Solid writeup"},
        )
        assert m1.status_code == 200
        assert m1.json()["judge_mark"]["marks"] == 85

        # While still PROVISIONAL, scoreboard hides awarded ctf_marks
        sb_mid = client.get("/api/v1/scoreboard")
        assert sb_mid.status_code == 200
        assert sb_mid.json()["board_status"] == "PROVISIONAL"
        mid_standings = {s["team_alias"]: s for s in sb_mid.json()["standings"]}
        assert mid_standings["Alpha"]["ctf_marks"] == 0
        assert mid_standings["Alpha"]["total_points"] == mid_standings["Alpha"]["live_points"]
        assert mid_standings["Alpha"]["ctf_status"] == "PENDING_JUDGING"

        # Reject oversized CSV (> 512 KB)
        oversized = b"team_slug,category,marks,max_marks,judge_notes\n" + (b"a" * (512 * 1024 + 10))
        too_big = client.post(
            "/api/v1/admin/ctf/judge-marks/import",
            headers=csrf,
            files={"file": ("big.csv", io.BytesIO(oversized), "text/csv")},
        )
        assert too_big.status_code == 413
        assert too_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

        # Reject marks > max_marks
        bad = client.post(
            "/api/v1/admin/ctf/judge-marks",
            headers=csrf,
            json={"team_slug": "alpha", "category": "pwn", "marks": 120, "max_marks": 100, "judge_notes": "Invalid"},
        )
        assert bad.status_code == 422

        # CSV import
        csv_body = "team_slug,category,marks,max_marks,judge_notes\nbeta,stego,90,100,Clean decode\n"
        imp = client.post(
            "/api/v1/admin/ctf/judge-marks/import",
            headers=csrf,
            files={"file": ("marks.csv", io.BytesIO(csv_body.encode("utf-8")), "text/csv")},
        )
        assert imp.status_code == 200
        assert imp.json()["imported_count"] == 1

        # Finalise event (idempotent)
        fin1 = client.post("/api/v1/admin/event/finalise", headers=csrf)
        assert fin1.status_code == 200
        assert fin1.json()["board_status"] == "FINAL"
        assert fin1.json()["already_finalised"] is False

        fin2 = client.post("/api/v1/admin/event/finalise", headers=csrf)
        assert fin2.status_code == 200
        assert fin2.json()["already_finalised"] is True

        # Scoreboard now FINAL with CTF marks included
        sb_after = client.get("/api/v1/scoreboard")
        assert sb_after.status_code == 200
        assert sb_after.json()["board_status"] == "FINAL"
        standings = {s["team_alias"]: s for s in sb_after.json()["standings"]}
        assert standings["Alpha"]["ctf_marks"] == 85
        assert standings["Beta"]["ctf_marks"] == 90
        assert standings["Beta"]["total_points"] == 90

        # Admin export JSON (no raw tokens/passwords)
        exp_json = client.get("/api/v1/admin/export?format=json")
        assert exp_json.status_code == 200
        raw_text = json.dumps(exp_json.json())
        assert "password_hash" not in raw_text
        assert "token_hash" not in raw_text
        assert len(exp_json.json()["judge_marks"]) == 2
        assert len(exp_json.json()["score_ledger"]) == 2
        assert len(exp_json.json()["audit_log"]) > 0

        # Admin export CSV
        exp_csv = client.get("/api/v1/admin/export?format=csv")
        assert exp_csv.status_code == 200
        assert "team_alias" in exp_csv.text
        assert "Beta" in exp_csv.text
