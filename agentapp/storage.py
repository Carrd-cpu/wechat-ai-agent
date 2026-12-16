"""JSON helpers and the SQLite state store.

Demo fixtures (customers / orders / knowledge) stay in JSON files so the project
remains dependency-free. Mutable state (sessions and tickets) is stored in
SQLite so concurrent requests and restarts do not corrupt a single JSON blob.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path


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

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    customer_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_no TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _migrate_legacy_json(self) -> None:
        """Import the old sessions.json / tickets.json once, if present."""
        sessions_file = self.db_path.parent / "sessions.json"
        tickets_file = self.db_path.parent / "tickets.json"
        with self._connect() as conn:
            session_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            if session_count == 0 and sessions_file.is_file():
                legacy = load_json(sessions_file, {})
                if isinstance(legacy, dict):
                    for customer_id, session in legacy.items():
                        if isinstance(session, dict):
                            conn.execute(
                                "INSERT OR REPLACE INTO sessions(customer_id, payload, updated_at) VALUES (?, ?, ?)",
                                (customer_id, json.dumps(session, ensure_ascii=False), now_str()),
                            )
            ticket_count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            if ticket_count == 0 and tickets_file.is_file():
                legacy = load_json(tickets_file, [])
                if isinstance(legacy, list):
                    for ticket in legacy:
                        if isinstance(ticket, dict) and ticket.get("ticket_no"):
                            conn.execute(
                                "INSERT OR REPLACE INTO tickets(ticket_no, payload, created_at) VALUES (?, ?, ?)",
                                (
                                    ticket["ticket_no"],
                                    json.dumps(ticket, ensure_ascii=False),
                                    ticket.get("created", now_str()),
                                ),
                            )

    # ---------------- sessions ---------------- #
    def load_sessions(self) -> dict[str, dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT customer_id, payload FROM sessions").fetchall()
        sessions: dict[str, dict] = {}
        for row in rows:
            try:
                sessions[row["customer_id"]] = json.loads(row["payload"])
            except json.JSONDecodeError:
                continue
        return sessions

    def save_session(self, session: dict) -> None:
        customer_id = session["customer_id"]
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sessions(customer_id, payload, updated_at) VALUES (?, ?, ?)",
                (customer_id, json.dumps(session, ensure_ascii=False), now_str()),
            )

    def delete_session(self, customer_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE customer_id = ?", (customer_id,))

    # ---------------- tickets ---------------- #
    def load_tickets(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM tickets ORDER BY rowid").fetchall()
        tickets: list[dict] = []
        for row in rows:
            try:
                tickets.append(json.loads(row["payload"]))
            except json.JSONDecodeError:
                continue
        return tickets

    def add_ticket(self, ticket: dict) -> None:
        ticket_no = ticket["ticket_no"]
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO tickets(ticket_no, payload, created_at) VALUES (?, ?, ?)",
                (ticket_no, json.dumps(ticket, ensure_ascii=False), ticket.get("created", now_str())),
            )
