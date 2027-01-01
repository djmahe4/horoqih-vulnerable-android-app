import re
import sqlite3
import uuid
import logging
import random
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any, AsyncIterator

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import (
    cookie_secure,
    configured_public_base_url,
    configured_secret_key,
    configured_session_ttl_seconds,
    database_path,
)
from .db import connect, initialize_database, transaction
from .security import (
    SlidingWindowRateLimiter,
    constant_time_equal,
    hash_password,
    new_join_code,
    new_token,
    token_hash,
    verify_password,
)
from .services.gates import DeviceSelector, GateClock, GateService
from .services.scoring import ScoringRules
from .services.stations import seed_database_stations
from .services.waves import WaveClock, WaveService

logger = logging.getLogger(__name__)

PARTICIPANT_COOKIE = "qrheist_session"
ADMIN_COOKIE = "qrheist_admin"
CSRF_COOKIE = "qrheist_csrf"
PREAUTH_CSRF_TTL = timedelta(minutes=10)
DUMMY_ADMIN_SALT = b"qrheist-dummy-admin-salt"
_, DUMMY_ADMIN_PASSWORD_HASH = hash_password("not-a-real-admin-password", DUMMY_ADMIN_SALT)


class APIError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(StrictModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=12, max_length=256)]


class TeamCreate(StrictModel):
    alias: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class JoinRequest(StrictModel):
    join_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=9, max_length=9)]
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class AvailabilityUpdate(StrictModel):
    available: bool
    reset_session: bool = False
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def api_error(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> APIError:
    return APIError(status_code, code, message, details)


def get_db(request: Request):
    connection = connect(request.app.state.database_path)
    try:
        yield connection
    finally:
        connection.close()


def error_response(status_code: int, code: str, message: str, details: dict[str, Any] | None = None):
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
            }
        },
    )


def set_cookie(response: Response, name: str, value: str, *, httponly: bool, max_age: int) -> None:
    response.set_cookie(
        name,
        value,
        httponly=httponly,
        secure=cookie_secure(),
        samesite="lax",
        path="/",
        max_age=max_age,
    )


def clear_auth_cookies(response: Response) -> None:
    for name in (PARTICIPANT_COOKIE, ADMIN_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=cookie_secure(), samesite="lax")


def get_session(request: Request, connection: sqlite3.Connection, role: str):
    cookie_name = ADMIN_COOKIE if role == "admin" else PARTICIPANT_COOKIE
    raw_token = request.cookies.get(cookie_name)
    if not raw_token:
        raise api_error(401, "UNAUTHORIZED", "Please sign in to continue.")
    session = connection.execute(
        """
        SELECT * FROM sessions
        WHERE token_hash = ? AND role = ? AND revoked_at IS NULL
        """,
        (token_hash(raw_token, request.app.state.secret_key), role),
    ).fetchone()
    if session is None or parse_iso(session["expires_at"]) <= utc_now():
        raise api_error(401, "UNAUTHORIZED", "Your session has expired. Please sign in again.")
    if role == "participant":
        connection.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
            (isoformat(utc_now()), token_hash(raw_token, request.app.state.secret_key)),
        )
    return session


def require_admin(request: Request, connection: sqlite3.Connection):
    return get_session(request, connection, "admin")


def require_participant(request: Request, connection: sqlite3.Connection):
    return get_session(request, connection, "participant")


def require_csrf(request: Request, connection: sqlite3.Connection) -> None:
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get("X-CSRF-Token")
    if not cookie_token or not header_token or not constant_time_equal(cookie_token, header_token):
        raise api_error(403, "CSRF_FAILED", "Refresh the page and try again.")

    secret_key = request.app.state.secret_key
    hashed = token_hash(cookie_token, secret_key)
    session_token = request.cookies.get(ADMIN_COOKIE) or request.cookies.get(PARTICIPANT_COOKIE)
    if session_token:
        session = connection.execute(
            """
            SELECT csrf_hash FROM sessions
            WHERE token_hash = ? AND revoked_at IS NULL
            """,
            (token_hash(session_token, secret_key),),
        ).fetchone()
        if session and constant_time_equal(session["csrf_hash"], hashed):
            return

    preauth = connection.execute(
        "SELECT expires_at FROM preauth_csrf WHERE token_hash = ?",
        (hashed,),
    ).fetchone()
    if preauth and parse_iso(preauth["expires_at"]) > utc_now():
        return
    raise api_error(403, "CSRF_FAILED", "Refresh the page and try again.")


def csrf_dependency(
    request: Request,
    connection: Annotated[sqlite3.Connection, Depends(get_db)],
) -> None:
    require_csrf(request, connection)


def participant_dependency(
    request: Request,
    connection: Annotated[sqlite3.Connection, Depends(get_db)],
):
    return require_participant(request, connection)


def admin_dependency(
    request: Request,
    connection: Annotated[sqlite3.Connection, Depends(get_db)],
):
    return require_admin(request, connection)


def create_session(
    connection: sqlite3.Connection,
    *,
    secret_key: str,
    session_ttl: timedelta,
    role: str,
    admin_id: str | None = None,
    participant_id: str | None = None,
    team_id: str | None = None,
    device_reg_id: str | None = None,
) -> tuple[str, str, str]:
    raw_token = new_token()
    csrf_token = new_token()
    now = isoformat(utc_now())
    expires_at = isoformat(utc_now() + session_ttl)
    connection.execute(
        """
        INSERT INTO sessions(
            token_hash, role, admin_id, participant_id, team_id, device_reg_id,
            csrf_hash, created_at, last_seen_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            token_hash(raw_token, secret_key),
            role,
            admin_id,
            participant_id,
            team_id,
            device_reg_id,
            token_hash(csrf_token, secret_key),
            now,
            now,
            expires_at,
        ),
    )
    return raw_token, csrf_token, expires_at


def request_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def slugify(alias: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", alias.lower()).strip("-")
    if not slug:
        raise api_error(422, "VALIDATION_ERROR", "Team alias must contain a letter or number.")
    return slug[:48]


def create_app(
    database: str | Path | None = None,
    *,
    secret_key: str | None = None,
    session_ttl_seconds: int | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    gate_clock: GateClock | None = None,
    gate_device_selector: DeviceSelector | None = None,
    wave_clock: WaveClock | None = None,
    wave_rng: random.Random | None = None,
    scoring_rules: ScoringRules | None = None,
) -> FastAPI:
    selected_database = Path(database) if database else database_path()
    selected_public_base_url = configured_public_base_url()
    selected_secret_key = secret_key if secret_key is not None else configured_secret_key()
    selected_session_ttl_seconds = (
        session_ttl_seconds if session_ttl_seconds is not None else configured_session_ttl_seconds()
    )
    if selected_session_ttl_seconds <= 0:
        raise ValueError("session_ttl_seconds must be a positive integer")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if len(application.state.secret_key.encode("utf-8")) < 32:
            raise RuntimeError("SECRET_KEY must be configured with at least 32 bytes.")
        initialize_database(application.state.database_path)
        seed_database_stations(application.state.database_path)
        application.state.wave_service.load()
        yield

    app = FastAPI(title="QR Heist x Tech Rush API", version="1.0.0", lifespan=lifespan)
    app.state.database_path = selected_database
    app.state.public_base_url = selected_public_base_url
    app.state.secret_key = selected_secret_key
    app.state.session_ttl = timedelta(seconds=selected_session_ttl_seconds)
    app.state.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
    app.state.gate_service = GateService(clock=gate_clock, device_selector=gate_device_selector)
    app.state.wave_service = WaveService(
        clock=wave_clock,
        rng=wave_rng,
        scoring_rules=scoring_rules,
    )

    @app.exception_handler(APIError)
    async def api_error_handler(_: Request, exc: APIError):
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError):
        return error_response(
            422,
            "VALIDATION_ERROR",
            "The request did not match the expected format.",
            {"fields": [str(error["loc"][-1]) for error in exc.errors() if error.get("loc")]},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException):
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        message = exc.detail if isinstance(exc.detail, str) else "The request could not be completed."
        return error_response(exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_: Request, exc: Exception):
        logger.error("Unhandled API error", exc_info=(type(exc), exc, exc.__traceback__))
        return error_response(500, "INTERNAL_ERROR", "An unexpected server error occurred.")

    @app.get("/health")
    def health(connection: Annotated[sqlite3.Connection, Depends(get_db)]):
        connection.execute("SELECT 1").fetchone()
        return {"status": "ok", "db": "ok"}

    @app.get("/api/v1/auth/csrf", status_code=204)
    def issue_csrf(
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
    ):
        now = utc_now()
        connection.execute("DELETE FROM preauth_csrf WHERE expires_at <= ?", (isoformat(now),))
        token = new_token()
        connection.execute(
            "INSERT INTO preauth_csrf(token_hash, expires_at) VALUES (?, ?)",
            (token_hash(token, request.app.state.secret_key), isoformat(now + PREAUTH_CSRF_TTL)),
        )
        set_cookie(
            response,
            CSRF_COOKIE,
            token,
            httponly=False,
            max_age=int(PREAUTH_CSRF_TTL.total_seconds()),
        )
        response.status_code = 204
        return response

    @app.post("/api/v1/admin/setup", dependencies=[Depends(csrf_dependency)])
    def admin_setup(
        body: Credentials,
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
    ):
        with transaction(connection):
            if connection.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
                raise api_error(409, "ADMIN_ALREADY_CONFIGURED", "Admin setup has already been completed.")
            salt, password_digest = hash_password(body.password)
            admin_id = f"adm_{uuid.uuid4().hex[:12]}"
            connection.execute(
                "INSERT INTO admins(id, username, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                (admin_id, body.username, salt, password_digest, isoformat(utc_now())),
            )
            token, csrf_token, _ = create_session(
                connection,
                secret_key=request.app.state.secret_key,
                session_ttl=request.app.state.session_ttl,
                role="admin",
                admin_id=admin_id,
            )
        session_max_age = int(request.app.state.session_ttl.total_seconds())
        response.delete_cookie(PARTICIPANT_COOKIE, path="/", secure=cookie_secure(), samesite="lax")
        set_cookie(response, ADMIN_COOKIE, token, httponly=True, max_age=session_max_age)
        set_cookie(response, CSRF_COOKIE, csrf_token, httponly=False, max_age=session_max_age)
        connection.execute(
            "DELETE FROM preauth_csrf WHERE token_hash = ?",
            (token_hash(request.cookies[CSRF_COOKIE], request.app.state.secret_key),),
        )
        return {"admin": {"id": admin_id, "username": body.username}}

    @app.post("/api/v1/admin/login", dependencies=[Depends(csrf_dependency)])
    def admin_login(
        body: Credentials,
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
    ):
        limiter = request.app.state.rate_limiter
        if not limiter.allow_admin_login(request_ip(request), body.username):
            raise api_error(429, "RATE_LIMITED", "Too many login attempts. Please wait before trying again.")
        admin = connection.execute(
            "SELECT * FROM admins WHERE username = ? COLLATE NOCASE",
            (body.username,),
        ).fetchone()
        if admin is None:
            verify_password(body.password, DUMMY_ADMIN_SALT, DUMMY_ADMIN_PASSWORD_HASH)
            valid_password = False
        else:
            valid_password = verify_password(body.password, admin["password_salt"], admin["password_hash"])
        if not valid_password:
            raise api_error(401, "UNAUTHORIZED", "Username or password is incorrect.")
        token, csrf_token, _ = create_session(
            connection,
            secret_key=request.app.state.secret_key,
            session_ttl=request.app.state.session_ttl,
            role="admin",
            admin_id=admin["id"],
        )
        session_max_age = int(request.app.state.session_ttl.total_seconds())
        response.delete_cookie(PARTICIPANT_COOKIE, path="/", secure=cookie_secure(), samesite="lax")
        set_cookie(response, ADMIN_COOKIE, token, httponly=True, max_age=session_max_age)
        set_cookie(response, CSRF_COOKIE, csrf_token, httponly=False, max_age=session_max_age)
        preauth = request.cookies.get(CSRF_COOKIE)
        if preauth:
            connection.execute(
                "DELETE FROM preauth_csrf WHERE token_hash = ?",
                (token_hash(preauth, request.app.state.secret_key),),
            )
        return {"admin": {"id": admin["id"], "username": admin["username"]}}

    @app.post("/api/v1/admin/logout", status_code=204, dependencies=[Depends(csrf_dependency)])
    def admin_logout(
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
        _: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        raw_token = request.cookies.get(ADMIN_COOKIE)
        connection.execute(
            "UPDATE sessions SET revoked_at = ? WHERE token_hash = ?",
            (isoformat(utc_now()), token_hash(raw_token, request.app.state.secret_key)),
        )
        clear_auth_cookies(response)
        response.status_code = 204
        return response

    @app.post(
        "/api/v1/admin/teams",
        dependencies=[Depends(csrf_dependency)],
    )
    def create_team(
        body: TeamCreate,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        team_id = f"t_{uuid.uuid4().hex[:12]}"
        slug = slugify(body.alias)
        created_at = isoformat(utc_now())
        join_codes: list[dict[str, str]] = []
        with transaction(connection):
            if connection.execute("SELECT 1 FROM teams WHERE slug = ?", (slug,)).fetchone():
                raise api_error(409, "TEAM_EXISTS", "A team with this alias already exists.")
            connection.execute(
                "INSERT INTO teams(id, alias, slug, created_at) VALUES (?, ?, ?, ?)",
                (team_id, body.alias, slug, created_at),
            )
            for slot_number in range(1, 5):
                participant_id = f"p_{uuid.uuid4().hex[:12]}"
                join_code = new_join_code()
                connection.execute(
                    "INSERT INTO participants(id, team_id, slot_number) VALUES (?, ?, ?)",
                    (participant_id, team_id, slot_number),
                )
                connection.execute(
                    "INSERT INTO join_codes(code_hash, participant_id, created_at) VALUES (?, ?, ?)",
                    (token_hash(join_code, request.app.state.secret_key), participant_id, created_at),
                )
                join_codes.append({"participant_id": participant_id, "join_code": join_code})
            connection.execute(
                "INSERT INTO audit_events(actor_admin_id, action, subject_id, created_at) VALUES (?, ?, ?, ?)",
                (admin["admin_id"], "TEAM_CREATED", team_id, created_at),
            )
        return {"team": {"id": team_id, "alias": body.alias, "slug": slug}, "join_codes": join_codes}

    @app.post("/api/v1/admin/participants/{participant_id}/availability", dependencies=[Depends(csrf_dependency)])
    def update_availability(
        participant_id: str,
        body: AvailabilityUpdate,
        request: Request,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
        admin: Annotated[sqlite3.Row, Depends(admin_dependency)],
    ):
        join_code: str | None = None
        now = isoformat(utc_now())
        with transaction(connection):
            participant = connection.execute(
                "SELECT id FROM participants WHERE id = ?",
                (participant_id,),
            ).fetchone()
            if participant is None:
                raise api_error(404, "PARTICIPANT_NOT_FOUND", "Participant slot was not found.")
            connection.execute(
                "UPDATE participants SET available = ? WHERE id = ?",
                (int(body.available), participant_id),
            )
            if body.reset_session:
                connection.execute(
                    "UPDATE sessions SET revoked_at = ? WHERE participant_id = ? AND revoked_at IS NULL",
                    (now, participant_id),
                )
                connection.execute(
                    "UPDATE participants SET device_reg_id = NULL WHERE id = ?",
                    (participant_id,),
                )
                connection.execute("DELETE FROM join_codes WHERE participant_id = ?", (participant_id,))
                join_code = new_join_code()
                connection.execute(
                    "INSERT INTO join_codes(code_hash, participant_id, created_at) VALUES (?, ?, ?)",
                    (token_hash(join_code, request.app.state.secret_key), participant_id, now),
                )
            connection.execute(
                """
                INSERT INTO audit_events(actor_admin_id, action, subject_id, reason, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (admin["admin_id"], "PARTICIPANT_AVAILABILITY_UPDATED", participant_id, body.reason, now),
            )
        result: dict[str, Any] = {"participant_id": participant_id, "available": body.available}
        if join_code:
            result["join_code"] = join_code
        return result

    @app.post("/api/v1/auth/join", dependencies=[Depends(csrf_dependency)])
    def join(
        body: JoinRequest,
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
    ):
        limiter = request.app.state.rate_limiter
        if not limiter.allow_join(request_ip(request)):
            raise api_error(429, "RATE_LIMITED", "Too many check-in attempts. Please wait before trying again.")
        join_hash = token_hash(body.join_code.upper(), request.app.state.secret_key)
        now = utc_now()
        with transaction(connection):
            row = connection.execute(
                """
                SELECT jc.code_hash, jc.consumed_at, p.id AS participant_id, p.team_id,
                       p.available, p.device_reg_id, t.alias, t.slug, t.live_points
                FROM join_codes jc
                JOIN participants p ON p.id = jc.participant_id
                JOIN teams t ON t.id = p.team_id
                WHERE jc.code_hash = ?
                """,
                (join_hash,),
            ).fetchone()
            if row is None:
                raise api_error(401, "INVALID_JOIN_CODE", "Join code is invalid.")
            active_count = connection.execute(
                "SELECT COUNT(*) FROM participants WHERE team_id = ? AND device_reg_id IS NOT NULL AND available = 1",
                (row["team_id"],),
            ).fetchone()[0]
            if active_count >= 4:
                raise api_error(409, "TEAM_FULL", "This team already has four active participants.")
            if not row["available"]:
                raise api_error(403, "PARTICIPANT_UNAVAILABLE", "This participant slot is unavailable.")
            if row["consumed_at"] is not None or row["device_reg_id"] is not None:
                raise api_error(409, "JOIN_CODE_USED", "This join code has already been used.")

            device_reg_id = f"dev_{uuid.uuid4().hex[:12]}"
            connection.execute(
                "UPDATE participants SET display_name = ?, device_reg_id = ? WHERE id = ?",
                (body.display_name, device_reg_id, row["participant_id"]),
            )
            connection.execute(
                "UPDATE join_codes SET consumed_at = ? WHERE code_hash = ?",
                (isoformat(now), join_hash),
            )
            session_token, csrf_token, _ = create_session(
                connection,
                secret_key=request.app.state.secret_key,
                session_ttl=request.app.state.session_ttl,
                role="participant",
                participant_id=row["participant_id"],
                team_id=row["team_id"],
                device_reg_id=device_reg_id,
            )
        preauth = request.cookies.get(CSRF_COOKIE)
        if preauth:
            connection.execute(
                "DELETE FROM preauth_csrf WHERE token_hash = ?",
                (token_hash(preauth, request.app.state.secret_key),),
            )
        response.delete_cookie(ADMIN_COOKIE, path="/", secure=cookie_secure(), samesite="lax")
        session_max_age = int(request.app.state.session_ttl.total_seconds())
        set_cookie(response, PARTICIPANT_COOKIE, session_token, httponly=True, max_age=session_max_age)
        set_cookie(response, CSRF_COOKIE, csrf_token, httponly=False, max_age=session_max_age)
        return {
            "device_reg_id": device_reg_id,
            "participant": {
                "id": row["participant_id"],
                "device_reg_id": device_reg_id,
                "display_name": body.display_name,
                "available": True,
            },
            "team": {"id": row["team_id"], "alias": row["alias"]},
        }

    @app.post("/api/v1/auth/logout", status_code=204, dependencies=[Depends(csrf_dependency)])
    def participant_logout(
        request: Request,
        response: Response,
        connection: Annotated[sqlite3.Connection, Depends(get_db)],
        _: Annotated[sqlite3.Row, Depends(participant_dependency)],
    ):
        raw_token = request.cookies.get(PARTICIPANT_COOKIE)
        connection.execute(
            "UPDATE sessions SET revoked_at = ? WHERE token_hash = ?",
            (isoformat(utc_now()), token_hash(raw_token, request.app.state.secret_key)),
        )
        clear_auth_cookies(response)
        response.status_code = 204
        return response

    from .routes.admin_ctf import create_admin_ctf_router
    from .routes.ctf import create_ctf_router
    from .routes.qr import create_qr_router
    from .routes.scoreboard import create_scoreboard_router
    from .routes.waves import create_waves_router

    app.include_router(
        create_qr_router(
            get_db_dependency=get_db,
            participant_dependency=participant_dependency,
            admin_dependency=admin_dependency,
            csrf_dependency=csrf_dependency,
            make_api_error=api_error,
        )
    )
    app.include_router(
        create_waves_router(
            get_db_dependency=get_db,
            participant_dependency=participant_dependency,
            admin_dependency=admin_dependency,
            csrf_dependency=csrf_dependency,
            make_api_error=api_error,
        )
    )
    app.include_router(
        create_ctf_router(
            get_db_dependency=get_db,
            participant_dependency=participant_dependency,
            csrf_dependency=csrf_dependency,
            make_api_error=api_error,
        )
    )
    app.include_router(
        create_admin_ctf_router(
            get_db_dependency=get_db,
            admin_dependency=admin_dependency,
            csrf_dependency=csrf_dependency,
            make_api_error=api_error,
        )
    )
    app.include_router(create_scoreboard_router(get_db_dependency=get_db))

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def ui_participant():
        return FileResponse(static_dir / "index.html")

    @app.get("/admin", include_in_schema=False)
    def ui_admin():
        return FileResponse(static_dir / "admin.html")

    @app.get("/projector", include_in_schema=False)
    def ui_projector():
        return FileResponse(static_dir / "projector.html")

    return app


app = create_app()
