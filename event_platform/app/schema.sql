CREATE TABLE IF NOT EXISTS event_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admins (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_salt BLOB NOT NULL,
    password_hash BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY,
    alias TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    live_points INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    slot_number INTEGER NOT NULL CHECK (slot_number BETWEEN 1 AND 4),
    display_name TEXT,
    device_reg_id TEXT UNIQUE,
    available INTEGER NOT NULL DEFAULT 1 CHECK (available IN (0, 1)),
    UNIQUE(team_id, slot_number)
);

CREATE TABLE IF NOT EXISTS join_codes (
    code_hash TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    consumed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_join_codes_participant ON join_codes(participant_id);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('admin', 'participant')),
    admin_id TEXT REFERENCES admins(id) ON DELETE CASCADE,
    participant_id TEXT REFERENCES participants(id) ON DELETE CASCADE,
    team_id TEXT REFERENCES teams(id) ON DELETE CASCADE,
    device_reg_id TEXT,
    csrf_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    CHECK (
        (role = 'admin' AND admin_id IS NOT NULL AND participant_id IS NULL AND team_id IS NULL)
        OR
        (role = 'participant' AND admin_id IS NULL AND participant_id IS NOT NULL AND team_id IS NOT NULL AND device_reg_id IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_sessions_participant ON sessions(participant_id);

CREATE TABLE IF NOT EXISTS stations (
    station_code TEXT PRIMARY KEY,
    category TEXT NOT NULL UNIQUE CHECK (category IN ('web', 'pwn', 'stego', 'crypto')),
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_station_gates (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    station_code TEXT NOT NULL REFERENCES stations(station_code),
    status TEXT NOT NULL CHECK (status IN ('LOCKED', 'COOLDOWN', 'UNLOCKED', 'NEEDS_ADMIN')),
    assigned_device_reg_id TEXT,
    redraw_count INTEGER NOT NULL DEFAULT 0 CHECK (redraw_count BETWEEN 0 AND 2),
    cooldown_until TEXT,
    unlocked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(team_id, station_code)
);
CREATE INDEX IF NOT EXISTS idx_team_station_gates_team ON team_station_gates(team_id);

CREATE TABLE IF NOT EXISTS team_station_gate_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id TEXT NOT NULL REFERENCES team_station_gates(id) ON DELETE CASCADE,
    device_reg_id TEXT NOT NULL,
    assignment_index INTEGER NOT NULL CHECK (assignment_index >= 0),
    assigned_at TEXT NOT NULL,
    UNIQUE(gate_id, assignment_index)
);

CREATE TABLE IF NOT EXISTS gate_scan_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gate_id TEXT REFERENCES team_station_gates(id) ON DELETE SET NULL,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    station_code TEXT NOT NULL REFERENCES stations(station_code),
    participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    device_reg_id TEXT NOT NULL,
    verdict TEXT NOT NULL,
    evaluated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gate_scan_attempts_gate ON gate_scan_attempts(gate_id, evaluated_at);

CREATE TABLE IF NOT EXISTS tech_rush_waves (
    wave_id TEXT PRIMARY KEY,
    question_id TEXT NOT NULL,
    audience TEXT NOT NULL CHECK (audience IN ('selected_participant', 'whole_team')),
    status TEXT NOT NULL CHECK (status IN ('DRAFT', 'OPEN', 'CLOSED', 'REVEALED')),
    window_seconds INTEGER NOT NULL CHECK (window_seconds BETWEEN 1 AND 3600),
    created_by TEXT REFERENCES admins(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    opened_at TEXT,
    closes_at TEXT,
    revealed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tech_rush_waves_status ON tech_rush_waves(status, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_tech_rush_wave
    ON tech_rush_waves(status) WHERE status = 'OPEN';

CREATE TABLE IF NOT EXISTS wave_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wave_id TEXT NOT NULL REFERENCES tech_rush_waves(wave_id) ON DELETE CASCADE,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    participant_id TEXT NOT NULL REFERENCES participants(id),
    assignment_index INTEGER NOT NULL DEFAULT 0,
    is_current INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0, 1)),
    assigned_at TEXT NOT NULL,
    UNIQUE(wave_id, team_id, assignment_index)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_current_wave_assignment
    ON wave_assignments(wave_id, team_id) WHERE is_current = 1;
CREATE INDEX IF NOT EXISTS idx_wave_assignments_team ON wave_assignments(team_id, wave_id);

CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    participant_id TEXT NOT NULL REFERENCES participants(id),
    source_type TEXT NOT NULL CHECK (source_type IN ('WAVE', 'STATION')),
    source_id TEXT NOT NULL,
    answer TEXT NOT NULL CHECK (answer IN ('A', 'B', 'C', 'D')),
    is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
    idempotency_key TEXT NOT NULL UNIQUE,
    submitted_at TEXT NOT NULL,
    UNIQUE(team_id, source_type, source_id)
);
CREATE INDEX IF NOT EXISTS idx_submissions_source ON submissions(source_type, source_id);

CREATE TABLE IF NOT EXISTS first_blood_awards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL CHECK (source_type IN ('WAVE', 'STATION')),
    source_id TEXT NOT NULL,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    awarded_at TEXT NOT NULL,
    UNIQUE(source_type, source_id)
);

CREATE TABLE IF NOT EXISTS score_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL CHECK (reason IN ('BASE', 'FAST_ANSWER_BONUS', 'FIRST_BLOOD_BONUS', 'ADMIN_ADJUST', 'CTF_JUDGE_MARK')),
    source_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_score_ledger_team ON score_ledger(team_id, id);

CREATE TABLE IF NOT EXISTS ctf_challenges (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('web', 'pwn', 'stego', 'crypto')),
    version TEXT NOT NULL,
    max_marks INTEGER NOT NULL CHECK (max_marks > 0),
    review_status TEXT NOT NULL,
    manifest_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(team_id, category)
);
CREATE INDEX IF NOT EXISTS idx_ctf_challenges_team ON ctf_challenges(team_id);

CREATE TABLE IF NOT EXISTS ctf_submissions (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('web', 'pwn', 'stego', 'crypto')),
    flag_or_note TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'RECORDED_PENDING_JUDGING' CHECK (status = 'RECORDED_PENDING_JUDGING'),
    submitted_at TEXT NOT NULL,
    UNIQUE(team_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_ctf_submissions_team_cat ON ctf_submissions(team_id, category);

CREATE TABLE IF NOT EXISTS ctf_judge_marks (
    id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN ('web', 'pwn', 'stego', 'crypto')),
    marks INTEGER NOT NULL CHECK (marks >= 0),
    max_marks INTEGER NOT NULL CHECK (max_marks > 0),
    judge_notes TEXT NOT NULL DEFAULT '',
    judge_admin_id TEXT REFERENCES admins(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    CHECK (marks <= max_marks),
    UNIQUE(team_id, category)
);
CREATE INDEX IF NOT EXISTS idx_ctf_judge_marks_team ON ctf_judge_marks(team_id);

CREATE TABLE IF NOT EXISTS event_snapshots (
    id TEXT PRIMARY KEY,
    snapshot_type TEXT NOT NULL CHECK (snapshot_type IN ('PROVISIONAL', 'FINAL')),
    payload_json TEXT NOT NULL,
    created_by TEXT REFERENCES admins(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS preauth_csrf (
    token_hash TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_admin_id TEXT REFERENCES admins(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    subject_id TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events are immutable');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events are immutable');
END;

CREATE TRIGGER IF NOT EXISTS score_ledger_no_update
BEFORE UPDATE ON score_ledger
BEGIN
    SELECT RAISE(ABORT, 'score_ledger is immutable');
END;

CREATE TRIGGER IF NOT EXISTS score_ledger_no_delete
BEFORE DELETE ON score_ledger
BEGIN
    SELECT RAISE(ABORT, 'score_ledger is immutable');
END;

INSERT OR IGNORE INTO event_settings(key, value) VALUES
    ('slug', 'qr-heist-26'),
    ('title', 'QR Heist x Tech Rush'),
    ('state', 'REGISTRATION_OPEN'),
    ('board_status', 'PROVISIONAL');
