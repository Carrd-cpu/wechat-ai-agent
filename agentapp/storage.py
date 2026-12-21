"""JSON helpers and the SQLite state store (tenant-scoped).

Demo fixtures (customers / orders / knowledge) stay in JSON files so the project
remains dependency-free. Mutable state (sessions and tickets) is stored in
SQLite, keyed by (tenant_id, ...) so tenants cannot read each other's state.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

DEFAULT_TENANT_ID = "t1"


def load_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    """Atomically write JSON so a crash cannot leave a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class SqliteStore:
    """Small SQLite-backed store for sessions and tickets."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._migrate_legacy_json()
        self._migrate_legacy_tables()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_sessions (
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, customer_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_tickets (
                    tenant_id TEXT NOT NULL,
                    ticket_no TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, ticket_no)
                )
                """
            )

    def _migrate_legacy_json(self) -> None:
        """Import the old sessions.json / tickets.json once, if present."""
        sessions_file = self.db_path.parent / "sessions.json"
        tickets_file = self.db_path.parent / "tickets.json"
        with self._connect() as conn:
            session_count = conn.execute("SELECT COUNT(*) FROM app_sessions").fetchone()[0]
            if session_count == 0 and sessions_file.is_file():
                legacy = load_json(sessions_file, {})
                if isinstance(legacy, dict):
                    for customer_id, session in legacy.items():
                        if isinstance(session, dict):
                            conn.execute(
                                "INSERT OR REPLACE INTO app_sessions(tenant_id, customer_id, payload, updated_at) VALUES (?, ?, ?, ?)",
                                (DEFAULT_TENANT_ID, customer_id, json.dumps(session, ensure_ascii=False), now_str()),
                            )
            ticket_count = conn.execute("SELECT COUNT(*) FROM app_tickets").fetchone()[0]
            if ticket_count == 0 and tickets_file.is_file():
                legacy = load_json(tickets_file, [])
                if isinstance(legacy, list):
                    for ticket in legacy:
                        if isinstance(ticket, dict) and ticket.get("ticket_no"):
                            conn.execute(
                                "INSERT OR REPLACE INTO app_tickets(tenant_id, ticket_no, payload, created_at) VALUES (?, ?, ?, ?)",
                                (
                                    DEFAULT_TENANT_ID,
                                    ticket["ticket_no"],
                                    json.dumps(ticket, ensure_ascii=False),
                                    ticket.get("created", now_str()),
                                ),
                            )

    def _migrate_legacy_tables(self) -> None:
        """Import state from the pre-multi-tenant `sessions` / `tickets` tables."""
        with self._connect() as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "sessions" in tables and conn.execute("SELECT COUNT(*) FROM app_sessions").fetchone()[0] == 0:
                rows = conn.execute("SELECT customer_id, payload FROM sessions").fetchall()
                for row in rows:
                    try:
                        payload = json.loads(row["payload"])
                    except json.JSONDecodeError:
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO app_sessions(tenant_id, customer_id, payload, updated_at) VALUES (?, ?, ?, ?)",
                        (DEFAULT_TENANT_ID, row["customer_id"], json.dumps(payload, ensure_ascii=False), now_str()),
                    )
            if "tickets" in tables and conn.execute("SELECT COUNT(*) FROM app_tickets").fetchone()[0] == 0:
                rows = conn.execute("SELECT ticket_no, payload FROM tickets").fetchall()
                for row in rows:
                    try:
                        payload = json.loads(row["payload"])
                    except json.JSONDecodeError:
                        continue
                    conn.execute(
                        "INSERT OR REPLACE INTO app_tickets(tenant_id, ticket_no, payload, created_at) VALUES (?, ?, ?, ?)",
                        (
                            DEFAULT_TENANT_ID,
                            row["ticket_no"],
                            json.dumps(payload, ensure_ascii=False),
                            payload.get("created", now_str()),
                        ),
                    )

    # ---------------- sessions ---------------- #
    def load_sessions(self, tenant_id: str = DEFAULT_TENANT_ID) -> dict[str, dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT customer_id, payload FROM app_sessions WHERE tenant_id = ?", (tenant_id,)
            ).fetchall()
        sessions: dict[str, dict] = {}
        for row in rows:
            try:
                sessions[row["customer_id"]] = json.loads(row["payload"])
            except json.JSONDecodeError:
                continue
        return sessions

    def save_session(self, tenant_id: str, session: dict) -> None:
        customer_id = session["customer_id"]
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_sessions(tenant_id, customer_id, payload, updated_at) VALUES (?, ?, ?, ?)",
                (tenant_id, customer_id, json.dumps(session, ensure_ascii=False), now_str()),
            )

    def delete_session(self, tenant_id: str, customer_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM app_sessions WHERE tenant_id = ? AND customer_id = ?", (tenant_id, customer_id)
            )

    # ---------------- tickets ---------------- #
    def load_tickets(self, tenant_id: str = DEFAULT_TENANT_ID) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM app_tickets WHERE tenant_id = ? ORDER BY rowid", (tenant_id,)
            ).fetchall()
        tickets: list[dict] = []
        for row in rows:
            try:
                tickets.append(json.loads(row["payload"]))
            except json.JSONDecodeError:
                continue
        return tickets

    def add_ticket(self, tenant_id: str, ticket: dict) -> None:
        ticket_no = ticket["ticket_no"]
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO app_tickets(tenant_id, ticket_no, payload, created_at) VALUES (?, ?, ?, ?)",
                (tenant_id, ticket_no, json.dumps(ticket, ensure_ascii=False), ticket.get("created", now_str())),
            )

    def reserve_ticket(self, tenant_id: str, build):
        """Run build against the committed ticket list under a write lock.

        build(tickets) returns (result, new_ticket_or_None). The dedupe check and
        insert happen in one IMMEDIATE transaction so concurrent duplicate
        submissions collapse to a single row instead of racing.
        """
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT payload FROM app_tickets WHERE tenant_id = ? ORDER BY rowid", (tenant_id,)
            ).fetchall()
            tickets: list[dict] = []
            for row in rows:
                try:
                    tickets.append(json.loads(row["payload"]))
                except json.JSONDecodeError:
                    continue
            result, ticket = build(tickets)
            if ticket is not None:
                conn.execute(
                    "INSERT INTO app_tickets(tenant_id, ticket_no, payload, created_at) VALUES (?, ?, ?, ?)",
                    (
                        tenant_id,
                        ticket["ticket_no"],
                        json.dumps(ticket, ensure_ascii=False),
                        ticket.get("created", now_str()),
                    ),
                )
            conn.execute("COMMIT")
            return result, ticket
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def update_ticket(self, tenant_id: str, ticket_no: str, mutate) -> dict | None:
        """Apply mutate(ticket) to one tenant-scoped ticket atomically."""
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT payload FROM app_tickets WHERE tenant_id = ? AND ticket_no = ?",
                (tenant_id, ticket_no),
            ).fetchone()
            if row is None:
                conn.execute("ROLLBACK")
                return None
            ticket = json.loads(row["payload"])
            if mutate(ticket) is False:
                conn.execute("ROLLBACK")
                return None
            conn.execute(
                "UPDATE app_tickets SET payload = ? WHERE tenant_id = ? AND ticket_no = ?",
                (json.dumps(ticket, ensure_ascii=False), tenant_id, ticket_no),
            )
            conn.execute("COMMIT")
            return ticket
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()
