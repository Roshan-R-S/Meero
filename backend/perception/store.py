"""Local evidence metadata for attributable perception and workflow results."""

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
class Evidence:
    evidence_id: str
    kind: str
    session_id: str
    task_id: str | None
    client_identity: str
    status: str
    created_at: float
    artifact_path: str | None
    sha256: str | None
    metadata: dict[str, Any]


class EvidenceStore:
    """Persist metadata only; OCR and accessibility text are never logged here."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = (
            db_path
            or getattr(config, "PERCEPTION_DB_PATH", "")
            or os.path.join(config.DATA_DIR, "perception.db")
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
                """CREATE TABLE IF NOT EXISTS evidence (
                    evidence_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    task_id TEXT,
                    client_identity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    artifact_path TEXT,
                    sha256 TEXT,
                    metadata_json TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_evidence_session ON evidence(session_id, created_at DESC)"
            )
            connection.commit()
            self._initialized = True
        return connection

    @staticmethod
    def _validate(session_id: str, kind: str, client_identity: str) -> None:
        if not session_id or len(session_id) > 128:
            raise ValueError("invalid_session_id")
        if not kind or len(kind) > 64:
            raise ValueError("invalid_evidence_kind")
        if not client_identity or len(client_identity) > 256:
            raise ValueError("invalid_client_identity")

    def record(
        self,
        *,
        kind: str,
        session_id: str,
        client_identity: str,
        status: str,
        task_id: str | None = None,
        artifact_path: str | None = None,
        sha256: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Evidence:
        self._validate(session_id, kind, client_identity)
        encoded_metadata = json.dumps(metadata or {}, sort_keys=True)
        if len(encoded_metadata.encode("utf-8")) > 8_192:
            raise ValueError("evidence_metadata_too_large")
        evidence = Evidence(
            evidence_id=uuid.uuid4().hex,
            kind=kind,
            session_id=session_id,
            task_id=task_id,
            client_identity=client_identity,
            status=status,
            created_at=time.time(),
            artifact_path=artifact_path,
            sha256=sha256,
            metadata=metadata or {},
        )
        with self._lock, contextlib.closing(self._connect()) as connection:
            with connection:
                connection.execute(
                    """INSERT INTO evidence (
                        evidence_id, kind, session_id, task_id, client_identity, status,
                        created_at, artifact_path, sha256, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        evidence.evidence_id,
                        evidence.kind,
                        evidence.session_id,
                        evidence.task_id,
                        evidence.client_identity,
                        evidence.status,
                        evidence.created_at,
                        evidence.artifact_path,
                        evidence.sha256,
                        encoded_metadata,
                    ),
                )
        return evidence

    def get(self, evidence_id: str, *, session_id: str) -> Evidence | None:
        self._validate(session_id, "_", "_")
        with self._lock, contextlib.closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM evidence WHERE evidence_id = ? AND session_id = ?",
                (evidence_id, session_id),
            ).fetchone()
        return self._row(row) if row else None

    def list(self, *, session_id: str, limit: int = 50) -> list[Evidence]:
        self._validate(session_id, "_", "_")
        with self._lock, contextlib.closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM evidence WHERE session_id = ? ORDER BY created_at DESC LIMIT ?",
                (session_id, max(1, min(limit, 100))),
            ).fetchall()
        return [self._row(row) for row in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> Evidence:
        return Evidence(
            evidence_id=row["evidence_id"],
            kind=row["kind"],
            session_id=row["session_id"],
            task_id=row["task_id"],
            client_identity=row["client_identity"],
            status=row["status"],
            created_at=row["created_at"],
            artifact_path=row["artifact_path"],
            sha256=row["sha256"],
            metadata=json.loads(row["metadata_json"]),
        )
