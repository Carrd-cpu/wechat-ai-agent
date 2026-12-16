"""Multi-tenant accounts and server-side sessions (standard library only).

MVP scope:
- tenants + users stored in SQLite
- PBKDF2-HMAC-SHA256 password hashing
- random session tokens stored hashed; expiry + revocation
- roles: admin, agent
- optional demo seed accounts for the local workspace

This is a development-grade baseline, not a production identity provider.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path

from .storage import now_str

_PASSWORD_ALGO = "pbkdf2_sha256"
_PASSWORD_ITERATIONS = 210_000
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
VALID_ROLES = ("admin", "agent")


class AuthValidationError(ValueError):
    """Invalid tenant / username / role / password."""


class DuplicateUserError(ValueError):
    """Username already exists inside the tenant."""


def hash_password(password: str, iterations: int = _PASSWORD_ITERATIONS) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise AuthValidationError("password must be at least 8 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{_PASSWORD_ALGO}${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, digest_hex = stored.split("$")
        if algo != _PASSWORD_ALGO:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _validate_id(value: str, field: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise AuthValidationError(f"invalid {field}: use 1-32 letters, digits, '_' or '-'")
    return value


def _public_user(row) -> dict:
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "username": row["username"],
        "role": row["role"],
        "active": bool(row["active"]),
        "created_at": row["created_at"],
    }


class AuthService:
    def __init__(self, db_path: str | Path, session_ttl_seconds: int = 12 * 3600, seed_demo: bool = True):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_ttl_seconds = int(session_ttl_seconds)
        self._init_schema()
        if seed_demo:
            self._seed_demo()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tenants (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    username TEXT NOT NULL COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin', 'agent')),
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    UNIQUE (tenant_id, username)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    tenant_id TEXT NOT NULL,
                    csrf_token TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )

    def _seed_demo(self) -> None:
        """Seed tenant t1 with admin/agent demo accounts for local demonstration."""
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM tenants WHERE id = ?", ("t1",)).fetchone():
                conn.execute(
                    "INSERT INTO tenants(id, name, created_at) VALUES (?, ?, ?)",
                    ("t1", "演示租户", now_str()),
                )
            user_count = conn.execute("SELECT COUNT(*) FROM users WHERE tenant_id = ?", ("t1",)).fetchone()[0]
            if user_count == 0:
                admin_pw = os.environ.get("AICS_DEMO_ADMIN_PASSWORD") or "admin123"
                agent_pw = os.environ.get("AICS_DEMO_AGENT_PASSWORD") or "agent123"
                conn.execute(
                    "INSERT INTO users(tenant_id, username, password_hash, role, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    ("t1", "admin", hash_password(admin_pw), "admin", now_str()),
                )
                conn.execute(
                    "INSERT INTO users(tenant_id, username, password_hash, role, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    ("t1", "agent", hash_password(agent_pw), "agent", now_str()),
                )

    # ---------------- tenants / users ---------------- #
    def list_tenants(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, name, created_at FROM tenants ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def create_tenant(self, tenant_id: str, name: str | None = None) -> dict:
        _validate_id(tenant_id, "tenant id")
        name = (name or tenant_id).strip()[:80] or tenant_id
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO tenants(id, name, created_at) VALUES (?, ?, ?)",
                    (tenant_id, name, now_str()),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError("tenant already exists") from exc
        return {"id": tenant_id, "name": name}

    def create_user(self, tenant_id: str, username: str, password: str, role: str = "agent") -> dict:
        _validate_id(tenant_id, "tenant id")
        _validate_id(username, "username")
        if role not in VALID_ROLES:
            raise AuthValidationError("role must be 'admin' or 'agent'")
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                raise AuthValidationError("unknown tenant")
        password_hash = hash_password(password)
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO users(tenant_id, username, password_hash, role, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                    (tenant_id, username, password_hash, role, now_str()),
                )
                user_id = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise DuplicateUserError("username already exists in this tenant") from exc
        return {
            "id": user_id,
            "tenant_id": tenant_id,
            "username": username,
            "role": role,
            "active": True,
            "created_at": now_str(),
        }

    def list_users(self, tenant_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, tenant_id, username, role, active, created_at FROM users WHERE tenant_id = ? ORDER BY id",
                (tenant_id,),
            ).fetchall()
        return [_public_user(row) for row in rows]

    def authenticate(self, tenant_id: str, username: str, password: str) -> dict | None:
        if not isinstance(tenant_id, str) or not isinstance(username, str) or not isinstance(password, str):
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, tenant_id, username, role, active, created_at, password_hash FROM users WHERE tenant_id = ? AND username = ?",
                (tenant_id, username),
            ).fetchone()
        if row is None or not row["active"]:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        return _public_user(row)

    def set_password(self, tenant_id: str, username: str, password: str) -> bool:
        password_hash = hash_password(password)
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE users SET password_hash = ? WHERE tenant_id = ? AND username = ?",
                (password_hash, tenant_id, username),
            )
            if cur.rowcount == 0:
                return False
            # Invalidate existing sessions for this user after a password change.
            conn.execute(
                "DELETE FROM auth_sessions WHERE user_id IN (SELECT id FROM users WHERE tenant_id = ? AND username = ?)",
                (tenant_id, username),
            )
        return True

    # ---------------- sessions ---------------- #
    def create_session(self, user_id: int, tenant_id: str) -> dict:
        token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = time.time()
        expires_at = now + self.session_ttl_seconds
        with self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
            conn.execute(
                "INSERT INTO auth_sessions(token_hash, user_id, tenant_id, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                (_hash_token(token), user_id, tenant_id, csrf_token, now_str(), expires_at),
            )
        return {
            "token": token,
            "csrf_token": csrf_token,
            "expires_at": expires_at,
            "max_age": self.session_ttl_seconds,
        }

    def get_session(self, token: str | None) -> dict | None:
        if not token:
            return None
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT s.token_hash, s.user_id, s.tenant_id, s.csrf_token, s.expires_at,
                       u.username, u.role, u.active
                FROM auth_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?
                """,
                (_hash_token(token),),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] <= now or not row["active"]:
                conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (row["token_hash"],))
                return None
        return {
            "user_id": row["user_id"],
            "tenant_id": row["tenant_id"],
            "username": row["username"],
            "role": row["role"],
            "csrf_token": row["csrf_token"],
            "expires_at": row["expires_at"],
        }

    def revoke_session(self, token: str | None) -> None:
        if not token:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (_hash_token(token),))
