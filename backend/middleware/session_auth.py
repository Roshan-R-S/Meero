"""Single-user Argon2id authentication with opaque, revocable local sessions."""

from __future__ import annotations

import contextlib
import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import config


@dataclass(frozen=True)
class AuthSession:
    token: str
    csrf_token: str
    expires_at: float


class SessionAuthStore:
    def __init__(self, db_path: str | Path | None = None, ttl_seconds: float | None = None):
        self.db_path = Path(
            db_path
            or getattr(config, "AUTH_SESSION_DB_PATH", Path(config.DATA_DIR) / "auth_sessions.db")
        )
        self.ttl_seconds = float(
            ttl_seconds or getattr(config, "AUTH_SESSION_TTL_SECONDS", 12 * 60 * 60)
        )
        self._lock = threading.Lock()
        self._initialized = False

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        if not self._initialized:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    csrf_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked_at REAL
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at)"
            )
            conn.commit()
            self._initialized = True
        return conn

    def create(self) -> AuthSession:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = time.time()
        expires = now + self.ttl_seconds
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "DELETE FROM auth_sessions WHERE expires_at <= ? OR revoked_at IS NOT NULL",
                    (now,),
                )
                conn.execute(
                    "INSERT INTO auth_sessions VALUES (?, ?, ?, ?, NULL)",
                    (self._digest(token), self._digest(csrf), now, expires),
                )
        return AuthSession(token=token, csrf_token=csrf, expires_at=expires)

    def validate(self, token: str | None, csrf_token: str | None = None) -> bool:
        if not token:
            return False
        now = time.time()
        with self._lock, contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT csrf_hash, expires_at, revoked_at FROM auth_sessions WHERE token_hash = ?",
                (self._digest(token),),
            ).fetchone()
        if row is None or row["revoked_at"] is not None or row["expires_at"] <= now:
            return False
        return csrf_token is None or secrets.compare_digest(
            row["csrf_hash"], self._digest(csrf_token)
        )

    def revoke(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                    (time.time(), self._digest(token)),
                )
        return cursor.rowcount == 1


def verify_argon2id(password: str, password_hash: str) -> bool:
    if not password_hash.startswith("$argon2id$"):
        return False
    try:
        from argon2 import PasswordHasher
        from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

        return PasswordHasher().verify(password_hash, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError, ImportError):
        return False


session_auth_store = SessionAuthStore()
