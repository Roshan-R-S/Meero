"""Session-scoped, preview-only calendar and mail drafts.

These records intentionally do not hold provider credentials and cannot send
mail or create remote calendar events. They are a reviewable local hand-off.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import config


@dataclass(frozen=True)
class IntegrationDraft:
    draft_id: str
    kind: str
    session_id: str
    task_id: str | None
    client_identity: str
    status: str
    payload: dict[str, Any]
    created_at: float


class IntegrationDraftStore:
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = (
            db_path
            or getattr(config, "INTEGRATION_DRAFTS_DB_PATH", "")
            or os.path.join(config.DATA_DIR, "integration_drafts.db")
        )
        self._lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        if not self._initialized:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS integration_drafts (
                    draft_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    task_id TEXT,
                    client_identity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_integration_drafts_session ON integration_drafts(session_id, created_at DESC)"
            )
            connection.commit()
            self._initialized = True
        return connection

    def create(
        self,
        *,
        kind: str,
        session_id: str,
        client_identity: str,
        payload: dict[str, Any],
        task_id: str | None = None,
    ) -> IntegrationDraft:
        if kind not in {"calendar_preview", "mail_draft"}:
            raise ValueError("unsupported_integration_draft")
        if (
            not session_id
            or len(session_id) > 128
            or not client_identity
            or len(client_identity) > 256
        ):
            raise ValueError("invalid_integration_scope")
        encoded = json.dumps(payload, sort_keys=True)
        if len(encoded.encode("utf-8")) > getattr(config, "INTEGRATION_DRAFT_MAX_BYTES", 16_384):
            raise ValueError("integration_draft_too_large")
        draft = IntegrationDraft(
            draft_id=uuid.uuid4().hex,
            kind=kind,
            session_id=session_id,
            task_id=task_id,
            client_identity=client_identity,
            status="draft",
            payload=payload,
            created_at=time.time(),
        )
        with self._lock, contextlib.closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO integration_drafts (
                        draft_id, kind, session_id, task_id, client_identity, status, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        draft.draft_id,
                        draft.kind,
                        draft.session_id,
                        draft.task_id,
                        draft.client_identity,
                        draft.status,
                        encoded,
                        draft.created_at,
                    ),
                )
        return draft

    def list(self, *, session_id: str, limit: int = 50) -> list[IntegrationDraft]:
        if not session_id or len(session_id) > 128:
            raise ValueError("invalid_integration_scope")
        with self._lock, contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM integration_drafts WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
                (session_id, max(1, min(limit, 100))),
            ).fetchall()
        return [self._row(row) for row in rows]

    def delete(self, draft_id: str, *, session_id: str) -> bool:
        with self._lock, contextlib.closing(self._connect()) as connection:
            with connection:
                result = connection.execute(
                    "DELETE FROM integration_drafts WHERE draft_id = ? AND session_id = ?",
                    (draft_id, session_id),
                )
        return result.rowcount > 0

    @staticmethod
    def _row(row: sqlite3.Row) -> IntegrationDraft:
        return IntegrationDraft(
            draft_id=row["draft_id"],
            kind=row["kind"],
            session_id=row["session_id"],
            task_id=row["task_id"],
            client_identity=row["client_identity"],
            status=row["status"],
            payload=json.loads(row["payload_json"]),
            created_at=row["created_at"],
        )
