import json
import random
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Sequence

from ..db import transaction
from .scoring import (
    ScoringRules,
    award_correct_submission,
    fast_answer_bonus,
    parse_timestamp,
    station_fast_answer_bonus,
)

QUESTIONS_PATH = Path(__file__).resolve().parents[2] / "data" / "tech_rush_questions.json"
OPTION_KEYS = ("A", "B", "C", "D")
WaveClock = Callable[[], datetime]


class WaveError(Exception):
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


def isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Wave clock must return a timezone-aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_questions(path: str | Path = QUESTIONS_PATH) -> dict[str, dict[str, object]]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to load Tech Rush questions from {path}") from exc
    if not isinstance(payload, list) or not payload:
        raise ValueError("Tech Rush question file must contain a non-empty JSON list.")

    questions: dict[str, dict[str, object]] = {}
    seen_stations: set[str] = set()
    required_fields = {
        "id",
        "topic",
        "prompt",
        "options",
        "correct_option",
        "base_points",
        "explanation",
    }
    allowed_fields = required_fields | {"station_code"}
    for question in payload:
        if not isinstance(question, dict) or not required_fields.issubset(question):
            raise ValueError("Every question must include all required MCQ fields.")
        if set(question) - allowed_fields:
            raise ValueError("Question contains unsupported fields.")
        question_id = question["id"]
        options = question["options"]
        if not isinstance(question_id, str) or not question_id or question_id in questions:
            raise ValueError("Question IDs must be unique non-empty strings.")
        if (
            not isinstance(options, dict)
            or set(options) != set(OPTION_KEYS)
            or not all(isinstance(value, str) and value.strip() for value in options.values())
        ):
            raise ValueError("Each question must have exactly four non-empty options keyed A, B, C, and D.")
        if question["correct_option"] not in OPTION_KEYS:
            raise ValueError("correct_option must be one of A, B, C, or D.")
        if not isinstance(question["base_points"], int) or question["base_points"] < 0:
            raise ValueError("base_points must be a non-negative integer.")
        for field in ("topic", "prompt", "explanation"):
            if not isinstance(question[field], str) or not question[field].strip():
                raise ValueError(f"{field} must be a non-empty string.")
        station_code = question.get("station_code")
        if station_code is not None:
            if not isinstance(station_code, str) or station_code in seen_stations:
                raise ValueError("Each station_code may be attached to only one question.")
            seen_stations.add(station_code)
        questions[question_id] = question
    return questions


class WaveService:
    def __init__(
        self,
        *,
        clock: WaveClock | None = None,
        rng: random.Random | None = None,
        questions_path: str | Path = QUESTIONS_PATH,
        scoring_rules: ScoringRules | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._rng = rng or random.Random()
        self._questions_path = Path(questions_path)
        self.scoring_rules = scoring_rules or ScoringRules()
        self._questions: dict[str, dict[str, object]] = {}

    def load(self) -> None:
        self._questions = load_questions(self._questions_path)

    @property
    def questions(self) -> dict[str, dict[str, object]]:
        if not self._questions:
            self.load()
        return self._questions

    def _now(self) -> str:
        return isoformat(self._clock())

    def now_iso(self) -> str:
        return self._now()

    def _public_question(self, question_id: str, *, reveal: bool = False) -> dict[str, object]:
        question = self.questions.get(question_id)
        if question is None:
            raise WaveError(404, "QUESTION_NOT_FOUND", "Question was not found.")
        public = {
            "id": question["id"],
            "topic": question["topic"],
            "prompt": question["prompt"],
            "type": "mcq",
            "options": [question["options"][key] for key in OPTION_KEYS],
        }
        if reveal:
            public["correct_option"] = question["correct_option"]
            public["explanation"] = question["explanation"]
        return public

    def _select_participant(
        self,
        connection: sqlite3.Connection,
        *,
        team_id: str,
        wave_id: str,
        current_participant_id: str | None = None,
    ) -> str | None:
        participants = connection.execute(
            """
            SELECT id FROM participants
            WHERE team_id = ? AND available = 1 AND device_reg_id IS NOT NULL
            ORDER BY slot_number
            """,
            (team_id,),
        ).fetchall()
        candidates = [row["id"] for row in participants if row["id"] != current_participant_id]
        previous = connection.execute(
            """
            SELECT wa.participant_id
            FROM wave_assignments wa
            JOIN tech_rush_waves w ON w.wave_id = wa.wave_id
            WHERE wa.team_id = ? AND w.wave_id != ? AND w.opened_at IS NOT NULL
            ORDER BY w.opened_at DESC, wa.assignment_index DESC
            LIMIT 1
            """,
            (team_id, wave_id),
        ).fetchone()
        if previous and len(candidates) > 1:
            without_previous = [candidate for candidate in candidates if candidate != previous["participant_id"]]
            if without_previous:
                candidates = without_previous
        return self._rng.choice(candidates) if candidates else None

    def create_wave(
        self,
        connection: sqlite3.Connection,
        *,
        question_id: str,
        audience: str,
        window_seconds: int,
        admin_id: str,
    ) -> dict[str, object]:
        if question_id not in self.questions:
            raise WaveError(422, "VALIDATION_ERROR", "Question ID is not in the reviewed question pack.")
        wave_id = f"w_{uuid.uuid4().hex[:12]}"
        created_at = self._now()
        with transaction(connection):
            connection.execute(
                """
                INSERT INTO tech_rush_waves(
                    wave_id, question_id, audience, status, window_seconds, created_by, created_at
                ) VALUES (?, ?, ?, 'DRAFT', ?, ?, ?)
                """,
                (wave_id, question_id, audience, window_seconds, admin_id, created_at),
            )
        return {
            "wave_id": wave_id,
            "question_id": question_id,
            "audience": audience,
            "status": "DRAFT",
            "window_seconds": window_seconds,
        }

    def open_wave(self, connection: sqlite3.Connection, *, wave_id: str) -> dict[str, object]:
        now = self._clock()
        opened_at = isoformat(now)
        with transaction(connection):
            wave = connection.execute(
                "SELECT * FROM tech_rush_waves WHERE wave_id = ?",
                (wave_id,),
            ).fetchone()
            if wave is None:
                raise WaveError(404, "WAVE_NOT_FOUND", "Wave was not found.")
            if wave["status"] != "DRAFT":
                raise WaveError(409, "ROUND_CLOSED", "Only a draft wave can be opened.")
            if connection.execute(
                "SELECT 1 FROM tech_rush_waves WHERE status = 'OPEN' LIMIT 1"
            ).fetchone():
                raise WaveError(409, "WAVE_ALREADY_OPEN", "Close the current wave before opening another.")
            closes_at = isoformat(now + timedelta(seconds=wave["window_seconds"]))
            connection.execute(
                "UPDATE tech_rush_waves SET status = 'OPEN', opened_at = ?, closes_at = ? WHERE wave_id = ?",
                (opened_at, closes_at, wave_id),
            )
            if wave["audience"] == "selected_participant":
                teams = connection.execute("SELECT id FROM teams ORDER BY id").fetchall()
                for team in teams:
                    participant_id = self._select_participant(
                        connection,
                        team_id=team["id"],
                        wave_id=wave_id,
                    )
                    if participant_id:
                        connection.execute(
                            """
                            INSERT INTO wave_assignments(wave_id, team_id, participant_id, assigned_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (wave_id, team["id"], participant_id, opened_at),
                        )
        return {"wave_id": wave_id, "status": "OPEN", "opened_at": opened_at, "closes_at": closes_at}

    def close_wave(self, connection: sqlite3.Connection, *, wave_id: str) -> dict[str, object]:
        now = self._now()
        with transaction(connection):
            wave = connection.execute(
                "SELECT status FROM tech_rush_waves WHERE wave_id = ?",
                (wave_id,),
            ).fetchone()
            if wave is None:
                raise WaveError(404, "WAVE_NOT_FOUND", "Wave was not found.")
            if wave["status"] not in {"OPEN", "CLOSED"}:
                raise WaveError(409, "ROUND_CLOSED", "Wave is not open for closing.")
            connection.execute(
                "UPDATE tech_rush_waves SET status = 'CLOSED' WHERE wave_id = ?",
                (wave_id,),
            )
        return {"wave_id": wave_id, "status": "CLOSED", "closed_at": now}

    def reveal_wave(self, connection: sqlite3.Connection, *, wave_id: str) -> dict[str, object]:
        now = self._now()
        with transaction(connection):
            wave = connection.execute(
                "SELECT * FROM tech_rush_waves WHERE wave_id = ?",
                (wave_id,),
            ).fetchone()
            if wave is None:
                raise WaveError(404, "WAVE_NOT_FOUND", "Wave was not found.")
            if wave["status"] == "OPEN" and parse_timestamp(now) < parse_timestamp(wave["closes_at"]):
                raise WaveError(409, "ROUND_CLOSED", "Close the answer window before revealing this wave.")
            if wave["status"] not in {"OPEN", "CLOSED", "REVEALED"}:
                raise WaveError(409, "ROUND_CLOSED", "Wave cannot be revealed in its current state.")
            connection.execute(
                "UPDATE tech_rush_waves SET status = 'REVEALED', revealed_at = COALESCE(revealed_at, ?) WHERE wave_id = ?",
                (now, wave_id),
            )
        return {"wave_id": wave_id, "status": "REVEALED", "revealed_at": now}

    def redraw(
        self,
        connection: sqlite3.Connection,
        *,
        wave_id: str,
        team_id: str,
        reason: str,
        admin_id: str,
    ) -> dict[str, object]:
        now = self._now()
        with transaction(connection):
            wave = connection.execute(
                "SELECT audience, status FROM tech_rush_waves WHERE wave_id = ?",
                (wave_id,),
            ).fetchone()
            if wave is None:
                raise WaveError(404, "WAVE_NOT_FOUND", "Wave was not found.")
            if wave["status"] != "OPEN" or wave["audience"] != "selected_participant":
                raise WaveError(409, "ROUND_CLOSED", "Only an open selected-participant wave can be redrawn.")
            current = connection.execute(
                """
                SELECT id, participant_id, assignment_index FROM wave_assignments
                WHERE wave_id = ? AND team_id = ? AND is_current = 1
                """,
                (wave_id, team_id),
            ).fetchone()
            if current is None:
                raise WaveError(404, "TEAM_ASSIGNMENT_NOT_FOUND", "Team has no participant assignment for this wave.")
            selected = self._select_participant(
                connection,
                team_id=team_id,
                wave_id=wave_id,
                current_participant_id=current["participant_id"],
            )
            if selected is None:
                raise WaveError(409, "NO_ELIGIBLE_PARTICIPANT", "No other eligible participant is available.")
            connection.execute(
                "UPDATE wave_assignments SET is_current = 0 WHERE id = ?",
                (current["id"],),
            )
            connection.execute(
                """
                INSERT INTO wave_assignments(
                    wave_id, team_id, participant_id, assignment_index, is_current, assigned_at
                ) VALUES (?, ?, ?, ?, 1, ?)
                """,
                (wave_id, team_id, selected, current["assignment_index"] + 1, now),
            )
            connection.execute(
                """
                INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
                VALUES (?, 'WAVE_REDRAW', ?, ?, ?)
                """,
                (admin_id, f"{wave_id}:{team_id}", reason, now),
            )
        return {"wave_id": wave_id, "team_id": team_id, "status": "REDRAWN"}

    def participant_wave_state(
        self,
        connection: sqlite3.Connection,
        *,
        team_id: str,
        participant_id: str,
    ) -> dict[str, object] | None:
        wave = connection.execute(
            """
            SELECT * FROM tech_rush_waves
            WHERE status IN ('OPEN', 'CLOSED', 'REVEALED')
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()
        if wave is None:
            return None

        role = "WHOLE_TEAM"
        assignment = None
        if wave["audience"] == "selected_participant":
            assignment = connection.execute(
                """
                SELECT participant_id FROM wave_assignments
                WHERE wave_id = ? AND team_id = ? AND is_current = 1
                """,
                (wave["wave_id"], team_id),
            ).fetchone()
            role = (
                "ASSIGNED"
                if assignment and assignment["participant_id"] == participant_id
                else "WAITING_ON_TEAMMATE"
            )

        submission = connection.execute(
            """
            SELECT is_correct FROM submissions
            WHERE team_id = ? AND source_type = 'WAVE' AND source_id = ?
            """,
            (team_id, wave["wave_id"]),
        ).fetchone()
        status = wave["status"]
        if status == "OPEN" and parse_timestamp(self._now()) >= parse_timestamp(wave["closes_at"]):
            status = "CLOSED"
        show_question = role != "WAITING_ON_TEAMMATE" or status == "REVEALED"
        return {
            "wave_id": wave["wave_id"],
            "audience": wave["audience"],
            "role_for_me": role,
            "status": status,
            "closes_at": wave["closes_at"],
            "question": self._public_question(wave["question_id"], reveal=status == "REVEALED")
            if show_question
            else None,
            "my_submission_status": "SUBMITTED" if submission else "NONE",
            "reveal": (
                {
                    "correct_option": self.questions[wave["question_id"]]["correct_option"],
                    "explanation": self.questions[wave["question_id"]]["explanation"],
                }
                if status == "REVEALED"
                else None
            ),
        }

    def station_quiz_state(
        self,
        connection: sqlite3.Connection,
        *,
        team_id: str,
        participant_id: str,
    ) -> list[dict[str, object]]:
        unlocked = connection.execute(
            """
            SELECT s.station_code, s.label, g.unlocked_at
            FROM stations s
            JOIN team_station_gates g ON g.station_code = s.station_code
            WHERE g.team_id = ? AND g.status = 'UNLOCKED'
            ORDER BY s.station_code
            """,
            (team_id,),
        ).fetchall()
        questions_by_station = {
            question["station_code"]: question
            for question in self.questions.values()
            if question.get("station_code")
        }
        result = []
        for station in unlocked:
            question = questions_by_station.get(station["station_code"])
            if question is None:
                continue
            submission = connection.execute(
                """
                SELECT is_correct FROM submissions
                WHERE team_id = ? AND source_type = 'STATION' AND source_id = ?
                """,
                (team_id, station["station_code"]),
            ).fetchone()
            solved = submission is not None and bool(submission["is_correct"])
            result.append(
                {
                    "station_code": station["station_code"],
                    "label": station["label"],
                    "unlocked_at": station["unlocked_at"],
                    "status": "SOLVED" if solved else ("SUBMITTED" if submission else "OPEN"),
                    "my_submission_status": "SUBMITTED" if submission else "NONE",
                    "question": self._public_question(question["id"], reveal=solved),
                    "reveal": (
                        {
                            "correct_option": question["correct_option"],
                            "explanation": question["explanation"],
                        }
                        if solved
                        else None
                    ),
                }
            )
        return result

    def _existing_idempotent_submission(
        self,
        connection: sqlite3.Connection,
        *,
        idempotency_key: str,
        team_id: str,
        source_type: str,
        source_id: str,
    ) -> dict[str, object] | None:
        existing = connection.execute(
            "SELECT * FROM submissions WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is None:
            return None
        if (
            existing["team_id"] != team_id
            or existing["source_type"] != source_type
            or existing["source_id"] != source_id
        ):
            raise WaveError(409, "IDEMPOTENCY_KEY_REUSED", "This idempotency key was already used.")
        return {"status": "SUBMITTED", "submitted_at": existing["submitted_at"]}

    def submit_wave(
        self,
        connection: sqlite3.Connection,
        *,
        wave_id: str,
        team_id: str,
        participant_id: str,
        answer: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        with transaction(connection):
            prior = self._existing_idempotent_submission(
                connection,
                idempotency_key=idempotency_key,
                team_id=team_id,
                source_type="WAVE",
                source_id=wave_id,
            )
            if prior:
                return prior
            wave = connection.execute(
                "SELECT * FROM tech_rush_waves WHERE wave_id = ?",
                (wave_id,),
            ).fetchone()
            if wave is None:
                raise WaveError(404, "WAVE_NOT_FOUND", "Wave was not found.")
            if wave["audience"] == "selected_participant":
                assignment = connection.execute(
                    """
                    SELECT participant_id FROM wave_assignments
                    WHERE wave_id = ? AND team_id = ? AND is_current = 1
                    """,
                    (wave_id, team_id),
                ).fetchone()
                if assignment is None or assignment["participant_id"] != participant_id:
                    return {"status": "NOT_SELECTED", "submitted_at": None}
            existing_team_submission = connection.execute(
                """
                SELECT 1 FROM submissions
                WHERE team_id = ? AND source_type = 'WAVE' AND source_id = ?
                """,
                (team_id, wave_id),
            ).fetchone()
            if existing_team_submission:
                return {"status": "ALREADY_SUBMITTED", "submitted_at": None}
            submitted_dt = self._clock()
            submitted_at = isoformat(submitted_dt)
            if (
                wave["status"] != "OPEN"
                or submitted_dt >= parse_timestamp(wave["closes_at"])
            ):
                return {"status": "LATE", "submitted_at": submitted_at}
            question = self.questions.get(wave["question_id"])
            if question is None:
                raise WaveError(500, "QUESTION_NOT_FOUND", "Wave question is not available.")
            is_correct = answer == question["correct_option"]
            connection.execute(
                """
                INSERT INTO submissions(
                    id, team_id, participant_id, source_type, source_id, answer,
                    is_correct, idempotency_key, submitted_at
                ) VALUES (?, ?, ?, 'WAVE', ?, ?, ?, ?, ?)
                """,
                (
                    f"sub_{uuid.uuid4().hex[:16]}",
                    team_id,
                    participant_id,
                    wave_id,
                    answer,
                    int(is_correct),
                    idempotency_key,
                    submitted_at,
                ),
            )
            if is_correct:
                fast_bonus = fast_answer_bonus(
                    submitted_dt,
                    parse_timestamp(wave["opened_at"]),
                    wave["window_seconds"],
                    self.scoring_rules.wave_fast_bonuses,
                )
                award_correct_submission(
                    connection,
                    team_id=team_id,
                    source_type="WAVE",
                    source_id=wave_id,
                    base_points=int(question["base_points"]),
                    fast_bonus=fast_bonus,
                    submitted_at=submitted_at,
                    first_blood_bonus=self.scoring_rules.first_blood_bonus,
                )
            return {"status": "SUBMITTED", "submitted_at": submitted_at}

    def submit_station(
        self,
        connection: sqlite3.Connection,
        *,
        station_code: str,
        team_id: str,
        participant_id: str,
        answer: str,
        idempotency_key: str,
    ) -> dict[str, object]:
        with transaction(connection):
            prior = self._existing_idempotent_submission(
                connection,
                idempotency_key=idempotency_key,
                team_id=team_id,
                source_type="STATION",
                source_id=station_code,
            )
            if prior:
                return prior
            gate = connection.execute(
                """
                SELECT unlocked_at FROM team_station_gates
                WHERE team_id = ? AND station_code = ? AND status = 'UNLOCKED'
                """,
                (team_id, station_code),
            ).fetchone()
            if gate is None:
                raise WaveError(403, "STATION_LOCKED", "Unlock this station before answering its quiz.")
            question = next(
                (
                    question for question in self.questions.values()
                    if question.get("station_code") == station_code
                ),
                None,
            )
            if question is None:
                raise WaveError(404, "QUESTION_NOT_FOUND", "No quiz question is attached to this station.")
            existing = connection.execute(
                """
                SELECT 1 FROM submissions
                WHERE team_id = ? AND source_type = 'STATION' AND source_id = ?
                """,
                (team_id, station_code),
            ).fetchone()
            if existing:
                return {"status": "ALREADY_SUBMITTED", "submitted_at": None}
            submitted_dt = self._clock()
            submitted_at = isoformat(submitted_dt)
            is_correct = answer == question["correct_option"]
            connection.execute(
                """
                INSERT INTO submissions(
                    id, team_id, participant_id, source_type, source_id, answer,
                    is_correct, idempotency_key, submitted_at
                ) VALUES (?, ?, ?, 'STATION', ?, ?, ?, ?, ?)
                """,
                (
                    f"sub_{uuid.uuid4().hex[:16]}",
                    team_id,
                    participant_id,
                    station_code,
                    answer,
                    int(is_correct),
                    idempotency_key,
                    submitted_at,
                ),
            )
            if is_correct:
                fast_bonus = station_fast_answer_bonus(
                    submitted_dt,
                    parse_timestamp(gate["unlocked_at"]),
                    self.scoring_rules.station_fast_bonuses,
                )
                award_correct_submission(
                    connection,
                    team_id=team_id,
                    source_type="STATION",
                    source_id=station_code,
                    base_points=int(question["base_points"]),
                    fast_bonus=fast_bonus,
                    submitted_at=submitted_at,
                    first_blood_bonus=self.scoring_rules.first_blood_bonus,
                )
            return {"status": "SUBMITTED", "submitted_at": submitted_at}
