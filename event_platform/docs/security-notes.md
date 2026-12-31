# Security Notes — QR Heist x Tech Rush

## Controls Implemented

- **Auth & Sessions:** `HttpOnly`, `SameSite=Lax` session cookies hashed with HMAC-SHA256 (`SECRET_KEY`); scrypt password hashing for admins; one-time hashed join codes.
- **CSRF Protection:** Double-submit cookie (`qrheist_csrf`) + `X-CSRF-Token` header required on all mutating endpoints.
- **Rate Limiting:** In-memory sliding-window limits on admin login, team join, QR scans, and submissions.
- **Immutable Ledgers:** SQLite triggers block `UPDATE`/`DELETE` on `score_ledger` and `audit_events`.
- **File & Judge Isolation:** `/static/` mounts only `app/static/`. Participant downloads resolve strictly inside `ctf_challenges/teams/<slug>/<category>/participant/`, rejecting `..`, symlinks, and `judge/`.
- **XSS Safety:** All UI scripts (`app.js`, `admin.js`, `projector.js`) use safe DOM APIs (`textContent`, `createElement`) — zero `innerHTML`.
- **Offline Android Boundary:** Offline `CtfManager`, `DatabaseHelper`, and `LocalHttpServer` remain isolated (`ISOLATED_CTF_TARGET_ONLY`) and never sync scores to FastAPI. `EventWebViewActivity` locks navigation and `VIDEO_CAPTURE` permission requests to the configured event origin.
- **Offline Tooling Wrapper:** `app/services/tooling.py` is never exposed over HTTP, enforces `--network none`, `--read-only`, non-root user, CPU/RAM/PID/timeout limits, and per-team/category read-only mounts.
- **Agent Harness:** Disabled stub (`AGENT_HARNESS_ENABLED=false`).

## Known Limitations (Honest Scope)

- **HTTP LAN (`COOKIE_SECURE=false`):** Acceptable on a trusted, isolated event Wi-Fi AP; do **not** expose directly to the public internet without a TLS reverse proxy and `COOKIE_SECURE=true`.
- **Join-code sharing:** One-time join codes bind a slot to a device session; physical sharing of unlocked phones cannot be prevented by software.
- **In-memory rate limiter:** Resets on server restart; run a single `uvicorn` worker.
- **Camera QR API:** `BarcodeDetector` is Chromium/WebView-dependent; manual station code input (`STN-01`..`STN-04`) is always available as fallback.
