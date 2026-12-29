"""Approved, session-scoped durable facts.

Facts are explicit user-controlled memory, distinct from conversation history.
No automatic extraction writes here: callers must create or correct a fact.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import config


@dataclass(frozen=True)
class Fact:
    key: str
    value: str
    provenance: str
    confidence: float
    created_at: float
    updated_at: float


class FactStore:
    def __init__(self, db_path: str | None = None):
        self.db_path = (
            db_path
            or getattr(config, "FACT_DB_PATH", "")
            or os.path.join(config.BASE_DIR, "data", "facts.db")
        )
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """CREATE TABLE IF NOT EXISTS facts (
                session_id TEXT NOT NULL,
                fact_key TEXT NOT NULL,
                fact_value TEXT NOT NULL,
                provenance TEXT NOT NULL,
                confidence REAL NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (session_id, fact_key)
            )"""
        )
        return conn

    @staticmethod
    def _validate(session_id: str, key: str, value: str | None = None) -> None:
        if not session_id or len(session_id) > 128:
            raise ValueError("invalid_session_id")
        if not key or len(key) > 128:
            raise ValueError("invalid_fact_key")
        if value is not None and (not value.strip() or len(value) > 2_000):
            raise ValueError("invalid_fact_value")

    def upsert(
        self,
        *,
        session_id: str,
        key: str,
        value: str,
        provenance: str = "user",
        confidence: float = 1.0,
        approved: bool = False,
    ) -> Fact:
        self._validate(session_id, key, value)
        if provenance == "llm_inferred" and not approved:
            raise ValueError("inferred_fact_requires_approval")
        if not 0 <= confidence <= 1:
            raise ValueError("invalid_fact_confidence")
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO facts (session_id, fact_key, fact_value, provenance, confidence, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, fact_key) DO UPDATE SET
                       fact_value = excluded.fact_value,
                       provenance = excluded.provenance,
                       confidence = excluded.confidence,
                       updated_at = excluded.updated_at""",
                (
                    session_id,
                    key.strip(),
                    value.strip(),
                    provenance[:128] or "user",
                    confidence,
                    now,
                    now,
                ),
            )
        return self.get(session_id=session_id, key=key)

    def get(self, *, session_id: str, key: str) -> Fact | None:
        self._validate(session_id, key)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM facts WHERE session_id = ? AND fact_key = ?",
                (session_id, key.strip()),
            ).fetchone()
        return self._row(row) if row else None

    def list(self, *, session_id: str, limit: int = 100) -> list[Fact]:
        self._validate(session_id, "_")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM facts WHERE session_id = ? ORDER BY updated_at DESC LIMIT ?",
                (session_id, max(1, min(limit, 500))),
            ).fetchall()
        return [self._row(row) for row in rows]

    def delete(self, *, session_id: str, key: str) -> bool:
        self._validate(session_id, key)
        with self._lock, self._connect() as conn:
            result = conn.execute(
                "DELETE FROM facts WHERE session_id = ? AND fact_key = ?", (session_id, key.strip())
            )
        return result.rowcount > 0

    @staticmethod
    def _row(row: sqlite3.Row) -> Fact:
        return Fact(
            key=row["fact_key"],
            value=row["fact_value"],
            provenance=row["provenance"],
            confidence=row["confidence"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
