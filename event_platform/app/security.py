import hashlib
import hmac
import secrets
import time
from collections import OrderedDict, deque
from threading import Lock
from typing import Callable, TypeAlias


BucketKey: TypeAlias = tuple[str, str]


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def new_join_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def hash_password(password: str, salt: bytes | None = None) -> tuple[bytes, bytes]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return salt, digest


def verify_password(password: str, salt: bytes, expected_hash: bytes) -> bool:
    _, actual_hash = hash_password(password, salt)
    return hmac.compare_digest(actual_hash, expected_hash)


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


class SlidingWindowRateLimiter:
    def __init__(
        self,
        *,
        window_seconds: float = 300,
        admin_ip_limit: int = 10,
        admin_username_limit: int = 10,
        join_ip_limit: int = 15,
        gate_scan_limit: int = 30,
        participant_submission_limit: int = 30,
        max_buckets: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self._lock = Lock()
        if max_buckets <= 0:
            raise ValueError("max_buckets must be greater than zero")
        self.max_buckets = max_buckets
        self._attempts: OrderedDict[BucketKey, deque[float]] = OrderedDict()
        self.configure(
            window_seconds=window_seconds,
            admin_ip_limit=admin_ip_limit,
            admin_username_limit=admin_username_limit,
            join_ip_limit=join_ip_limit,
            gate_scan_limit=gate_scan_limit,
            participant_submission_limit=participant_submission_limit,
        )

    def configure(
        self,
        *,
        window_seconds: float | None = None,
        admin_ip_limit: int | None = None,
        admin_username_limit: int | None = None,
        join_ip_limit: int | None = None,
        gate_scan_limit: int | None = None,
        participant_submission_limit: int | None = None,
    ) -> None:
        values = {
            "window_seconds": window_seconds,
            "admin_ip_limit": admin_ip_limit,
            "admin_username_limit": admin_username_limit,
            "join_ip_limit": join_ip_limit,
            "gate_scan_limit": gate_scan_limit,
            "participant_submission_limit": participant_submission_limit,
        }
        for name, value in values.items():
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be greater than zero")
        with self._lock:
            if window_seconds is not None:
                self.window_seconds = float(window_seconds)
            if admin_ip_limit is not None:
                self.admin_ip_limit = admin_ip_limit
            if admin_username_limit is not None:
                self.admin_username_limit = admin_username_limit
            if join_ip_limit is not None:
                self.join_ip_limit = join_ip_limit
            if gate_scan_limit is not None:
                self.gate_scan_limit = gate_scan_limit
            if participant_submission_limit is not None:
                self.participant_submission_limit = participant_submission_limit
            self._attempts.clear()

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()

    def _prune(self, bucket_key: BucketKey, cutoff: float) -> deque[float] | None:
        attempts = self._attempts.get(bucket_key)
        if attempts is None:
            return None
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if not attempts:
            del self._attempts[bucket_key]
            return None
        self._attempts.move_to_end(bucket_key)
        return attempts

    def _sweep_expired(self, cutoff: float) -> None:
        for bucket_key in tuple(self._attempts):
            self._prune(bucket_key, cutoff)

    def _allow(self, category: str, key: str, limit: int, now: float) -> bool:
        bucket_key = (category, key)
        cutoff = now - self.window_seconds
        attempts = self._prune(bucket_key, cutoff)
        if attempts is not None and len(attempts) >= limit:
            return False
        if attempts is None:
            if len(self._attempts) >= self.max_buckets:
                self._sweep_expired(cutoff)
            if len(self._attempts) >= self.max_buckets:
                self._attempts.popitem(last=False)
            attempts = deque()
            self._attempts[bucket_key] = attempts
        self._attempts.move_to_end(bucket_key)
        attempts.append(now)
        return True

    def allow_admin_login(self, ip_address: str, username: str) -> bool:
        with self._lock:
            now = self._clock()
            ip_allowed = self._allow("admin_login_ip", ip_address, self.admin_ip_limit, now)
            username_allowed = self._allow(
                "admin_login_username",
                username.strip().casefold(),
                self.admin_username_limit,
                now,
            )
            return ip_allowed and username_allowed

    def allow_join(self, ip_address: str) -> bool:
        with self._lock:
            return self._allow("join_ip", ip_address, self.join_ip_limit, self._clock())

    def allow_gate_scan(self, session_key: str) -> bool:
        with self._lock:
            return self._allow("gate_scan_session", session_key, self.gate_scan_limit, self._clock())

    def allow_participant_submission(self, session_key: str) -> bool:
        with self._lock:
            return self._allow(
                "participant_submission_session",
                session_key,
                self.participant_submission_limit,
                self._clock(),
            )
