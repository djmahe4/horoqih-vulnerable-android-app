# QR Heist x Tech Rush — event platform

P1/P2 provide the FastAPI/SQLite authentication and QR-gate foundation. It is separate from
the Android application in the parent directory and does not use or modify it.

## Run locally

```sh
cd event_platform
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

By default, the database is stored at `data/event_platform.db`. Set
`SECRET_KEY` to a stable, random value of at least 32 bytes and set
`DATABASE_PATH`, `COOKIE_SECURE`, and `SESSION_TTL_SECONDS` in the process
environment as needed. Session lifetime defaults to six hours. `.env.example`
lists supported settings but the application does not load it automatically.
Set up the first admin using `POST /api/v1/admin/setup`; there is no default
admin password.

Before any POST request, call `GET /api/v1/auth/csrf` and echo the
`qrheist_csrf` cookie in the `X-CSRF-Token` header. Admin team creation returns
four join codes once. Only their hashes are persisted.

Login and join endpoints use in-memory sliding-window limits (10 admin logins
per five minutes per IP and username; 15 joins per five minutes per IP).
Deploy one application process behind the event Wi-Fi reverse proxy; no device
polling or heartbeat is needed.

Four static stations (`STN-01` through `STN-04`) are seeded at startup. An
authenticated admin can download printable PNGs from
`GET /api/v1/admin/stations/{station_code}/qr.png`; each encodes only the
station code. Participants scan or type the code through
`POST /api/v1/qr/scan`. Gates are isolated per team and station, use a
180-second cooldown after wrong-device scans, and permit at most two timed
reassignments before fixing the third assignee. Admin gate overrides require a
reason and append immutable audit entries.

## Docs

- [Event Runbook](docs/event-runbook.md) — organiser laptop setup, QR printing, APK signing, volunteer cheatsheet, post-event judging & export.
- [Security Notes](docs/security-notes.md) — threat model, controls, and honest LAN limitations.

## Tests

```sh
python -m pytest -q
```
