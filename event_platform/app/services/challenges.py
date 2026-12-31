from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

CATEGORIES = ("web", "pwn", "stego", "crypto")
CATEGORY_TO_STATION = {
    "web": "STN-01",
    "pwn": "STN-02",
    "stego": "STN-03",
    "crypto": "STN-04",
}
DEFAULT_CTF_BASE_DIR = Path(__file__).resolve().parents[2] / "ctf_challenges"
MAX_CHALLENGES_PER_TEAM = 4


class PackValidationError(ValueError):
    """Raised when a CTF pack manifest or directory layout is invalid."""


@dataclass(frozen=True)
class ChallengeManifest:
    id: str
    team_slug: str
    category: str
    version: str
    max_marks: int
    review_status: str
    artifacts: dict[str, str]
    manifest_path: Path


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(manifest_path: Path, expected_team_slug: str, expected_category: str) -> ChallengeManifest:
    if not manifest_path.is_file():
        raise PackValidationError(f"Missing manifest: {manifest_path}")
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise PackValidationError(f"Manifest must be a mapping: {manifest_path}")

    required = {"id", "version", "category", "max_marks", "artifacts", "review_status"}
    missing = required - raw.keys()
    if missing:
        raise PackValidationError(f"Manifest missing fields {sorted(missing)}: {manifest_path}")

    category = str(raw["category"])
    if category not in CATEGORIES or category != expected_category:
        raise PackValidationError(
            f"Manifest category '{category}' does not match expected '{expected_category}': {manifest_path}"
        )

    max_marks = raw["max_marks"]
    if not isinstance(max_marks, int) or max_marks <= 0:
        raise PackValidationError(f"max_marks must be positive int: {manifest_path}")

    artifacts = raw["artifacts"]
    if not isinstance(artifacts, dict):
        raise PackValidationError(f"artifacts must be a mapping of relative path -> sha256: {manifest_path}")

    participant_dir = (manifest_path.parent / "participant").resolve()
    if not participant_dir.is_dir():
        raise PackValidationError(f"Missing participant/ directory: {participant_dir}")

    judge_dir = (manifest_path.parent / "judge").resolve()
    if not (judge_dir / "writeup.md").is_file():
        raise PackValidationError(f"Missing judge/writeup.md: {judge_dir}")

    for rel_path, expected_hash in artifacts.items():
        if not isinstance(rel_path, str) or not isinstance(expected_hash, str):
            raise PackValidationError(f"Invalid artifact entry in {manifest_path}")
        if rel_path.startswith("/") or ".." in Path(rel_path).parts:
            raise PackValidationError(f"Unsafe artifact path '{rel_path}' in {manifest_path}")
        target = (participant_dir / rel_path).resolve()
        if participant_dir not in target.parents:
            raise PackValidationError(f"Artifact escapes participant/ directory: {rel_path}")
        if not target.is_file():
            raise PackValidationError(f"Artifact missing on disk: {target}")
        actual_hash = sha256_file(target)
        if actual_hash != expected_hash.lower():
            raise PackValidationError(
                f"Checksum mismatch for {target}: expected {expected_hash}, got {actual_hash}"
            )

    return ChallengeManifest(
        id=str(raw["id"]),
        team_slug=expected_team_slug,
        category=category,
        version=str(raw["version"]),
        max_marks=max_marks,
        review_status=str(raw["review_status"]),
        artifacts={str(k): str(v).lower() for k, v in artifacts.items()},
        manifest_path=manifest_path,
    )


def validate_ctf_pack(base_dir: Path | None = None) -> dict[str, dict[str, ChallengeManifest]]:
    root = (base_dir or DEFAULT_CTF_BASE_DIR) / "teams"
    if not root.is_dir():
        raise PackValidationError(f"CTF teams directory not found: {root}")

    result: dict[str, dict[str, ChallengeManifest]] = {}
    for team_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        team_slug = team_dir.name
        categories = sorted(p.name for p in team_dir.iterdir() if p.is_dir())
        if len(categories) > MAX_CHALLENGES_PER_TEAM:
            raise PackValidationError(
                f"Team '{team_slug}' has {len(categories)} challenges; max allowed is {MAX_CHALLENGES_PER_TEAM}"
            )
        team_manifests: dict[str, ChallengeManifest] = {}
        for category in categories:
            if category not in CATEGORIES:
                raise PackValidationError(f"Invalid category '{category}' for team '{team_slug}'")
            manifest = load_manifest(team_dir / category / "manifest.yaml", team_slug, category)
            team_manifests[category] = manifest
        result[team_slug] = team_manifests
    return result


def resolve_participant_file(base_dir: Path, team_slug: str, category: str, filename: str) -> Path:
    if category not in CATEGORIES:
        raise ValueError("Invalid category")
    if not filename or "/" in filename or "\\" in filename or ".." in filename or filename == "judge":
        raise ValueError("Invalid filename")

    participant_dir = (base_dir / "teams" / team_slug / category / "participant").resolve()
    if not participant_dir.is_dir():
        raise FileNotFoundError("Challenge workspace not found")

    candidate = (participant_dir / filename).resolve()
    if participant_dir not in candidate.parents:
        raise ValueError("Path escapes participant directory")
    if candidate.is_symlink() or not candidate.is_file():
        raise FileNotFoundError("Artifact not found")
    return candidate


def is_station_unlocked(connection: sqlite3.Connection, team_id: str, category: str) -> bool:
    station_code = CATEGORY_TO_STATION.get(category)
    if not station_code:
        return False
    row = connection.execute(
        "SELECT status FROM team_station_gates WHERE team_id = ? AND station_code = ?",
        (team_id, station_code),
    ).fetchone()
    return row is not None and row["status"] == "UNLOCKED"


class IdempotencyConflictError(ValueError):
    """Raised when an idempotency key is reused with a different payload."""


def record_ctf_submission(
    connection: sqlite3.Connection,
    *,
    team_id: str,
    participant_id: str,
    category: str,
    flag_or_note: str,
    idempotency_key: str,
) -> dict[str, Any]:
    existing = connection.execute(
        "SELECT * FROM ctf_submissions WHERE team_id = ? AND idempotency_key = ?",
        (team_id, idempotency_key),
    ).fetchone()
    if existing:
        if existing["category"] != category or existing["flag_or_note"] != flag_or_note:
            raise IdempotencyConflictError("Idempotency key already used with a different submission.")
        return {
            "submission_id": existing["id"],
            "category": existing["category"],
            "status": existing["status"],
            "submitted_at": existing["submitted_at"],
            "idempotent_replay": True,
        }

    submission_id = f"csub_{uuid.uuid4().hex[:12]}"
    submitted_at = utc_now_iso()
    try:
        connection.execute(
            """
            INSERT INTO ctf_submissions(
                id, team_id, participant_id, category, flag_or_note, idempotency_key, status, submitted_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'RECORDED_PENDING_JUDGING', ?)
            """,
            (submission_id, team_id, participant_id, category, flag_or_note, idempotency_key, submitted_at),
        )
    except sqlite3.IntegrityError:
        existing = connection.execute(
            "SELECT * FROM ctf_submissions WHERE team_id = ? AND idempotency_key = ?",
            (team_id, idempotency_key),
        ).fetchone()
        if existing and existing["category"] == category and existing["flag_or_note"] == flag_or_note:
            return {
                "submission_id": existing["id"],
                "category": existing["category"],
                "status": existing["status"],
                "submitted_at": existing["submitted_at"],
                "idempotent_replay": True,
            }
        raise IdempotencyConflictError("Idempotency key already used with a different submission.")
    return {
        "submission_id": submission_id,
        "category": category,
        "status": "RECORDED_PENDING_JUDGING",
        "submitted_at": submitted_at,
        "idempotent_replay": False,
    }


def upsert_judge_mark(
    connection: sqlite3.Connection,
    *,
    team_slug: str,
    category: str,
    marks: int,
    max_marks: int,
    judge_notes: str,
    admin_id: str,
) -> dict[str, Any]:
    if category not in CATEGORIES:
        raise ValueError(f"Invalid category: {category}")
    if marks < 0 or max_marks <= 0 or marks > max_marks:
        raise ValueError(f"marks ({marks}) must be between 0 and max_marks ({max_marks})")

    team = connection.execute("SELECT id, alias, slug FROM teams WHERE slug = ?", (team_slug,)).fetchone()
    if team is None:
        raise LookupError(f"Team not found: {team_slug}")

    now = utc_now_iso()
    existing = connection.execute(
        "SELECT id, marks FROM ctf_judge_marks WHERE team_id = ? AND category = ?",
        (team["id"], category),
    ).fetchone()

    if existing:
        previous_marks = int(existing["marks"])
        delta = marks - previous_marks
        mark_id = existing["id"]
        connection.execute(
            """
            UPDATE ctf_judge_marks
            SET marks = ?, max_marks = ?, judge_notes = ?, judge_admin_id = ?, created_at = ?
            WHERE id = ?
            """,
            (marks, max_marks, judge_notes, admin_id, now, mark_id),
        )
    else:
        delta = marks
        mark_id = f"cjm_{uuid.uuid4().hex[:12]}"
        connection.execute(
            """
            INSERT INTO ctf_judge_marks(id, team_id, category, marks, max_marks, judge_notes, judge_admin_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mark_id, team["id"], category, marks, max_marks, judge_notes, admin_id, now),
        )

    if delta != 0:
        connection.execute(
            """
            INSERT INTO score_ledger(team_id, delta, reason, source_type, source_id, created_at)
            VALUES (?, ?, 'CTF_JUDGE_MARK', 'CTF', ?, ?)
            """,
            (team["id"], delta, f"{category}:{mark_id}", now),
        )

    connection.execute(
        """
        INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
        VALUES (?, 'CTF_JUDGE_MARK_RECORDED', ?, ?, ?)
        """,
        (admin_id, f"{team_slug}:{category}", f"marks={marks}/{max_marks}", now),
    )
    return {
        "id": mark_id,
        "team_slug": team_slug,
        "category": category,
        "marks": marks,
        "max_marks": max_marks,
        "judge_notes": judge_notes,
        "delta": delta,
    }


def import_judge_marks_csv(
    connection: sqlite3.Connection,
    *,
    csv_text: str,
    admin_id: str,
) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(csv_text))
    required_cols = {"team_slug", "category", "marks", "max_marks"}
    if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
        raise ValueError(f"CSV must contain headers: {sorted(required_cols)}")

    imported: list[dict[str, Any]] = []
    for row in reader:
        team_slug = (row.get("team_slug") or "").strip()
        category = (row.get("category") or "").strip()
        marks = int((row.get("marks") or "").strip())
        max_marks = int((row.get("max_marks") or "").strip())
        judge_notes = (row.get("judge_notes") or "").strip()
        imported.append(
            upsert_judge_mark(
                connection,
                team_slug=team_slug,
                category=category,
                marks=marks,
                max_marks=max_marks,
                judge_notes=judge_notes,
                admin_id=admin_id,
            )
        )
    return imported


def build_export_payload(connection: sqlite3.Connection) -> dict[str, Any]:
    settings = dict(connection.execute("SELECT key, value FROM event_settings").fetchall())
    standings_rows = connection.execute(
        """
        SELECT t.id, t.alias, t.slug, t.live_points,
               COALESCE((SELECT SUM(m.marks) FROM ctf_judge_marks m WHERE m.team_id = t.id), 0) AS ctf_marks,
               (SELECT COUNT(*) FROM first_blood_awards f WHERE f.team_id = t.id) AS first_blood_count,
               (SELECT COUNT(*) FROM team_station_gates g WHERE g.team_id = t.id AND g.status = 'UNLOCKED') AS stations_unlocked
        FROM teams t
        ORDER BY (t.live_points + COALESCE((SELECT SUM(m.marks) FROM ctf_judge_marks m WHERE m.team_id = t.id), 0)) DESC,
                 t.alias COLLATE NOCASE ASC
        """
    ).fetchall()
    standings = [
        {
            "rank": idx,
            "team_alias": row["alias"],
            "team_slug": row["slug"],
            "live_points": row["live_points"],
            "ctf_marks": row["ctf_marks"],
            "total_points": row["live_points"] + row["ctf_marks"],
            "first_blood_count": row["first_blood_count"],
            "stations_unlocked": row["stations_unlocked"],
        }
        for idx, row in enumerate(standings_rows, start=1)
    ]
    score_ledger = [
        dict(row)
        for row in connection.execute(
            "SELECT id, team_id, delta, reason, source_type, source_id, created_at FROM score_ledger ORDER BY id ASC"
        ).fetchall()
    ]
    judge_marks = [
        dict(row)
        for row in connection.execute(
            """
            SELECT m.id, t.slug AS team_slug, m.category, m.marks, m.max_marks, m.judge_notes, m.judge_admin_id, m.created_at
            FROM ctf_judge_marks m
            JOIN teams t ON t.id = m.team_id
            ORDER BY t.slug ASC, m.category ASC
            """
        ).fetchall()
    ]
    audit_log = [
        dict(row)
        for row in connection.execute(
            "SELECT id, actor_admin_id, action, subject_id, reason, created_at FROM audit_events ORDER BY id ASC"
        ).fetchall()
    ]
    provisional_snapshot = connection.execute(
        "SELECT id, payload_json, created_at FROM event_snapshots WHERE snapshot_type = 'PROVISIONAL' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    return {
        "exported_at": utc_now_iso(),
        "event_state": settings.get("state", "REGISTRATION_OPEN"),
        "board_status": settings.get("board_status", "PROVISIONAL"),
        "provisional_snapshot": json.loads(provisional_snapshot["payload_json"]) if provisional_snapshot else None,
        "final_standings": standings,
        "score_ledger": score_ledger,
        "judge_marks": judge_marks,
        "audit_log": audit_log,
    }


def export_payload_to_csv(payload: dict[str, Any]) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["rank", "team_alias", "team_slug", "live_points", "ctf_marks", "total_points", "first_blood_count", "stations_unlocked"]
    )
    for row in payload["final_standings"]:
        writer.writerow(
            [
                row["rank"],
                row["team_alias"],
                row["team_slug"],
                row["live_points"],
                row["ctf_marks"],
                row["total_points"],
                row["first_blood_count"],
                row["stations_unlocked"],
            ]
        )
    return output.getvalue()


def finalise_event(connection: sqlite3.Connection, *, admin_id: str) -> dict[str, Any]:
    settings = dict(connection.execute("SELECT key, value FROM event_settings").fetchall())
    if settings.get("board_status") == "FINAL":
        return {"board_status": "FINAL", "already_finalised": True}

    now = utc_now_iso()
    provisional = build_export_payload(connection)
    connection.execute(
        "INSERT INTO event_snapshots(id, snapshot_type, payload_json, created_by, created_at) VALUES (?, 'PROVISIONAL', ?, ?, ?)",
        (f"snap_{uuid.uuid4().hex[:12]}", json.dumps(provisional), admin_id, now),
    )
    connection.execute(
        "UPDATE event_settings SET value = 'FINAL' WHERE key = 'board_status'"
    )
    final_payload = build_export_payload(connection)
    connection.execute(
        "INSERT INTO event_snapshots(id, snapshot_type, payload_json, created_by, created_at) VALUES (?, 'FINAL', ?, ?, ?)",
        (f"snap_{uuid.uuid4().hex[:12]}", json.dumps(final_payload), admin_id, now),
    )
    connection.execute(
        "INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at) VALUES (?, 'EVENT_FINALISED', 'event', 'Results locked and scoreboard finalised', ?)",
        (admin_id, now),
    )
    return {"board_status": "FINAL", "already_finalised": False, "finalised_at": now}
