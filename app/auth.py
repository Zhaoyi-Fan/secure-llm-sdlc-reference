import math
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from threading import Lock

import jwt

from .config import settings
from .db import get_conn
from .passwords import verify_password

# Hashed against when the username does not exist, so that response time does
# not reveal which usernames are real. authenticate() never accepts this path.
_UNKNOWN_USER_SALT = "00" * 16
_UNKNOWN_USER_HASH = "00" * 32


class LoginThrottle:
    """Limit failed logins for each (client address, username) pair.

    The client address is part of the key so that failures from one client
    cannot lock the same customer out from another client.

    Limits: state lives in this process only. Several workers each keep their
    own count, and a restart clears it, because there is no shared store. A
    caller who changes address gets a new budget, and clients behind one proxy
    share an address unless the server is configured to trust that proxy.
    Trying one password on many usernames is not limited. When the table is
    full, the oldest entry is dropped and its count is lost.
    """

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 300,
        max_entries: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_failures = max_failures
        self._window_seconds = window_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = Lock()
        # key -> (window start, attempts). A window never moves once it starts,
        # so insertion order is also age order.
        self._entries: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def reserve(self, client: str, username: str) -> int:
        """Count an attempt; return 0 if allowed, else the seconds to wait.

        An attempt counts as failed until clear() is called, so parallel
        requests cannot pass the limit while a password is still being hashed.
        """
        key = (client, username)
        with self._lock:
            now = self._clock()
            while self._entries:
                oldest_start, _ = next(iter(self._entries.values()))
                if now - oldest_start < self._window_seconds:
                    break
                self._entries.popitem(last=False)

            start, attempts = self._entries.get(key, (now, 0))
            if attempts >= self._max_failures:
                return max(1, math.ceil(start + self._window_seconds - now))
            if key not in self._entries and len(self._entries) >= self._max_entries:
                self._entries.popitem(last=False)
            self._entries[key] = (start, attempts + 1)
            return 0

    def clear(self, client: str, username: str) -> None:
        """Forget earlier failures after a successful login."""
        with self._lock:
            self._entries.pop((client, username), None)


login_throttle = LoginThrottle()


def _signing_secret() -> str:
    if len(settings.jwt_secret.encode("utf-8")) < 32:
        raise RuntimeError("JWT_SECRET must contain at least 32 bytes")
    return settings.jwt_secret


def validate_auth_config() -> None:
    """Fail before serving requests when signing configuration is unsafe."""
    _signing_secret()


def create_token(user_id: int, username: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "username": username,
        "iat": now,
        "exp": now + timedelta(seconds=settings.jwt_ttl_seconds),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    return jwt.encode(payload, _signing_secret(), algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict:
    return jwt.decode(
        token,
        _signing_secret(),
        algorithms=[settings.jwt_algorithm],
        audience=settings.jwt_audience,
        issuer=settings.jwt_issuer,
        options={"require": ["sub", "username", "iat", "exp", "iss", "aud"]},
    )


def authenticate(username: str, password: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, salt FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if row is None:
        verify_password(password, _UNKNOWN_USER_SALT, _UNKNOWN_USER_HASH)
        return None
    if not verify_password(password, row["salt"], row["password_hash"]):
        return None
    return {"id": row["id"], "username": row["username"]}
