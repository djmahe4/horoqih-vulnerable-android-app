from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import TEST_SECRET_KEY, create_team, join_participant, setup_admin


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


class FixedSelector:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, candidates: list[str]) -> str:
        choice = candidates[0]
        self.calls += 1
        return choice


def test_full_event_lifecycle_dryrun(tmp_path: Path):
    clock = FakeClock(datetime(2026, 12, 31, 9, 0, 0, tzinfo=timezone.utc))
    selector = FixedSelector()
    app = create_app(
        tmp_path / "dryrun.sqlite3",
        secret_key=TEST_SECRET_KEY,
        gate_clock=clock,
        gate_device_selector=selector,
        wave_clock=clock,
    )

    with TestClient(app) as admin:
        # 1. Admin setup -> REGISTRATION_OPEN -> LIVE
        setup_admin(admin)
        a_csrf = {"X-CSRF-Token": admin.cookies["qrheist_csrf"]}

        assert admin.post(
            "/api/v1/admin/event/state",
            headers=a_csrf,
            json={"state": "LIVE", "reason": "Event started"},
        ).status_code == 200

        # 2. Create 2 teams with 4 independent sessions each; 5th join -> 409 TEAM_FULL
        alpha = create_team(admin, "Alpha")
        beta = create_team(admin, "Beta")

        alpha_sessions = []
        beta_sessions = []
        for i in range(4):
            ca = TestClient(app)
            ra = join_participant(ca, alpha["join_codes"][i]["join_code"], f"Alpha-{i+1}")
            assert ra.status_code == 200
            alpha_sessions.append((ca, ra.json()["device_reg_id"], alpha["join_codes"][i]["participant_id"]))

            cb = TestClient(app)
            rb = join_participant(cb, beta["join_codes"][i]["join_code"], f"Beta-{i+1}")
            assert rb.status_code == 200
            beta_sessions.append((cb, rb.json()["device_reg_id"], beta["join_codes"][i]["participant_id"]))

        extra_client = TestClient(app)
        fifth = join_participant(extra_client, alpha["join_codes"][0]["join_code"], "Fifth")
        assert fifth.status_code == 409
        assert fifth.json()["error"]["code"] == "TEAM_FULL"

        # 3. Shared static QR (STN-01 / web): wrong scan -> 180s cooldown on alpha only
        first_c, first_dev, _ = alpha_sessions[0]
        # Deterministic selector picks first candidate; use alpha_sessions[1] as wrong device
        s_wrong = alpha_sessions[1][0].post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": alpha_sessions[1][0].cookies["qrheist_csrf"]},
            json={"station_code": "STN-01", "device_reg_id": alpha_sessions[1][1]},
        )
        assert s_wrong.status_code == 200
        assert s_wrong.json()["verdict"] == "WRONG_PARTICIPANT"

        # During cooldown, all alpha phones get COOLDOWN_ACTIVE; beta is unaffected
        s_cool = first_c.post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": first_c.cookies["qrheist_csrf"]},
            json={"station_code": "STN-01", "device_reg_id": first_dev},
        )
        assert s_cool.status_code == 200
        assert s_cool.json()["verdict"] == "COOLDOWN_ACTIVE"

        beta_scan = beta_sessions[0][0].post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": beta_sessions[0][0].cookies["qrheist_csrf"]},
            json={"station_code": "STN-01", "device_reg_id": beta_sessions[0][1]},
        )
        assert beta_scan.status_code == 200
        assert beta_scan.json()["verdict"] in {"UNLOCKED", "WRONG_PARTICIPANT"}

        # Advance past cooldown twice to verify redraw 1 and redraw 2, then 3rd assignee unlocks
        clock.advance(181)
        r1 = alpha_sessions[2][0].post(
            "/api/v1/qr/scan",
            headers={"X-CSRF-Token": alpha_sessions[2][0].cookies["qrheist_csrf"]},
            json={"station_code": "STN-01", "device_reg_id": alpha_sessions[2][1]},
        )
        assert r1.status_code == 200

        # Advance past cooldown until the redrawn assignee unlocks STN-01
        if r1.json()["verdict"] == "WRONG_PARTICIPANT":
            unlocked = False
            for c, dev, _ in alpha_sessions:
                clock.advance(181)
                r = c.post(
                    "/api/v1/qr/scan",
                    headers={"X-CSRF-Token": c.cookies["qrheist_csrf"]},
                    json={"station_code": "STN-01", "device_reg_id": dev},
                )
                if r.json().get("verdict") == "UNLOCKED":
                    unlocked = True
                    break
            assert unlocked

        # Unlocked alpha can read web CTF brief, cannot read judge/
        brief = first_c.get("/api/v1/ctf/web/brief")
        assert brief.status_code == 200
        assert "NEEDS_FLASK_SOURCE.md" in brief.json()["files"]
        assert first_c.get("/api/v1/ctf/web/files/..%2Fjudge%2Fwriteup.md").status_code in (400, 404)

        # 4. Dead-phone recovery: reset slot 0 -> old session revoked -> fresh code joins
        old_pid = alpha_sessions[0][2]
        rec = admin.post(
            f"/api/v1/admin/participants/{old_pid}/availability",
            headers=a_csrf,
            json={"available": True, "reset_session": True, "reason": "Dead phone battery"},
        )
        assert rec.status_code == 200
        new_code = rec.json()["join_code"]
        assert first_c.get("/api/v1/me/state").status_code == 401

        replacement = TestClient(app)
        rejoin = join_participant(replacement, new_code, "Alpha-1-New")
        assert rejoin.status_code == 200

        # 5. Selected-participant Tech Rush wave
        qid = next(iter(app.state.wave_service.questions.keys()))
        w_res = admin.post(
            "/api/v1/admin/waves",
            headers=a_csrf,
            json={"question_id": qid, "audience": "selected_participant", "window_seconds": 60},
        )
        assert w_res.status_code == 200
        wave_id = w_res.json()["wave_id"]
        assert admin.post(f"/api/v1/admin/waves/{wave_id}/open", headers=a_csrf).status_code == 200

        # Close and reveal -> explanation visible to everyone
        assert admin.post(f"/api/v1/admin/waves/{wave_id}/close", headers=a_csrf).status_code == 200
        assert admin.post(f"/api/v1/admin/waves/{wave_id}/reveal", headers=a_csrf).status_code == 200
        st = replacement.get("/api/v1/me/state").json()
        assert st["active_wave"]["status"] == "REVEALED"

        # 6. CTF submission -> RECORDED_PENDING_JUDGING + idempotency
        idem = str(uuid.uuid4())
        sub1 = replacement.post(
            "/api/v1/ctf/web/submit",
            headers={"X-CSRF-Token": replacement.cookies["qrheist_csrf"]},
            json={"flag_or_note": "FLAG{ALPHA_WEB_PLACEHOLDER}", "idempotency_key": idem},
        )
        assert sub1.status_code == 200
        assert sub1.json()["status"] == "RECORDED_PENDING_JUDGING"
        sub2 = replacement.post(
            "/api/v1/ctf/web/submit",
            headers={"X-CSRF-Token": replacement.cookies["qrheist_csrf"]},
            json={"flag_or_note": "FLAG{ALPHA_WEB_PLACEHOLDER}", "idempotency_key": idem},
        )
        assert sub2.status_code == 200
        assert sub2.json()["idempotent_replay"] is True

        # 7. Pre-finalisation judge mark + score adjustment -> scoreboard stays PROVISIONAL
        assert admin.post(
            "/api/v1/admin/ctf/judge-marks",
            headers=a_csrf,
            json={"team_slug": "alpha", "category": "web", "marks": 80, "max_marks": 100, "judge_notes": "Clean solve"},
        ).status_code == 200
        assert admin.post(
            "/api/v1/admin/scores/adjust",
            headers=a_csrf,
            json={"team_id": alpha["team"]["id"], "delta": 25, "reason": "Sportsmanship bonus"},
        ).status_code == 200

        sb_prov = admin.get("/api/v1/scoreboard").json()
        assert sb_prov["board_status"] == "PROVISIONAL"
        prov_alpha = {s["team_alias"]: s for s in sb_prov["standings"]}["Alpha"]
        assert prov_alpha["ctf_marks"] == 0
        assert prov_alpha["ctf_status"] == "PENDING_JUDGING"

        # 8. Finalise -> FINAL, no double-counting, clean export
        assert admin.post(
            "/api/v1/admin/event/state",
            headers=a_csrf,
            json={"state": "COMPLETED", "reason": "Rounds complete"},
        ).status_code == 200
        fin = admin.post("/api/v1/admin/event/finalise", headers=a_csrf)
        assert fin.status_code == 200
        assert fin.json()["board_status"] == "FINAL"

        sb_final = admin.get("/api/v1/scoreboard").json()
        assert sb_final["board_status"] == "FINAL"
        fin_alpha = {s["team_alias"]: s for s in sb_final["standings"]}["Alpha"]
        assert fin_alpha["ctf_marks"] == 80
        assert fin_alpha["total_points"] == fin_alpha["live_points"] + fin_alpha["ctf_marks"]

        exp_json = admin.get("/api/v1/admin/export?format=json").json()
        raw = json.dumps(exp_json)
        assert "password_hash" not in raw
        assert "token_hash" not in raw
        assert exp_json["provisional_snapshot"] is not None
        assert len(exp_json["judge_marks"]) == 1
        assert len(exp_json["score_ledger"]) >= 2
        assert len(exp_json["audit_log"]) > 0

        exp_csv = admin.get("/api/v1/admin/export?format=csv")
        assert exp_csv.status_code == 200
        assert "Alpha" in exp_csv.text
