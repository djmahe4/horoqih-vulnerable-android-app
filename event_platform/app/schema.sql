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

INSERT OR IGNORE INTO event_settings(key, value) VALUES
    ('slug', 'qr-heist-26'),
    ('title', 'QR Heist x Tech Rush'),
    ('state', 'REGISTRATION_OPEN'),
    ('board_status', 'PROVISIONAL');
