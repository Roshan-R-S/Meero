"""SQLite persistence for resumable local task plans.

Task records deliberately keep machine-readable tool arguments and results so
completed effects are not replayed after a restart.  They are scoped to the
local session and are never written to audit logs.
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
from typing import Any, Iterable

import config
from core.action_capabilities import RetryPolicy
from core.tool_registry import get_tool_spec


@dataclass(frozen=True)
class TaskStepRecord:
    position: int
    tool_name: str
    args: dict[str, Any]
    status: str
    result: dict[str, Any] | None = None
    retry_policy: str = RetryPolicy.MANUAL_REVIEW.value
    attempt_count: int = 0
    execution_id: str | None = None
    started_at: float | None = None


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    session_id: str
    command_id: str | None
    status: str
    created_at: float
    updated_at: float
    steps: tuple[TaskStepRecord, ...]


class TaskStore:
    """Small transactional store; callers decide when a task may resume."""

    def __init__(self, db_path: str | None = None):
        configured = db_path or getattr(config, "TASK_DB_PATH", "")
        self.db_path = configured or os.path.join(config.BASE_DIR, "data", "tasks.db")
        self._lock = threading.Lock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        if not self._initialized:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    command_id TEXT,
                    status TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS task_steps (
                    task_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    args_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    retry_policy TEXT NOT NULL DEFAULT 'manual_review',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    execution_id TEXT,
                    started_at REAL,
                    PRIMARY KEY (task_id, position),
                    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id, updated_at DESC)"
            )
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(task_steps)").fetchall()
            }
            migrations = {
                "retry_policy": "TEXT NOT NULL DEFAULT 'manual_review'",
                "attempt_count": "INTEGER NOT NULL DEFAULT 0",
                "execution_id": "TEXT",
                "started_at": "REAL",
            }
            for name, definition in migrations.items():
                if name not in columns:
                    conn.execute(f"ALTER TABLE task_steps ADD COLUMN {name} {definition}")
            conn.commit()
            self._initialized = True
        return conn

    def create(
        self,
        steps: Iterable[dict[str, Any]],
        *,
        session_id: str,
        command_id: str | None = None,
    ) -> TaskRecord:
        raw_steps = tuple(steps)
        if not raw_steps:
            raise ValueError("A task must contain at least one step")
        max_steps = getattr(config, "TASK_MAX_STEPS", 8)
        if len(raw_steps) > max_steps:
            raise ValueError("Task exceeds the configured step limit")

        max_argument_bytes = getattr(config, "TASK_MAX_STEP_ARGUMENT_BYTES", 8_192)
        normalized_steps: list[tuple[str, str, str]] = []
        for step in raw_steps:
            tool_name = step.get("tool") if isinstance(step, dict) else None
            args = step.get("args", {}) if isinstance(step, dict) else None
            if not isinstance(tool_name, str) or not isinstance(args, dict):
                raise ValueError("Task steps must provide a tool and object arguments")
            try:
                args_json = json.dumps(args, sort_keys=True)
            except (TypeError, ValueError) as exc:
                raise ValueError("Task step arguments must be JSON serializable") from exc
            if len(args_json.encode("utf-8")) > max_argument_bytes:
                raise ValueError("Task step arguments exceed the configured size limit")
            tool_spec = get_tool_spec(tool_name)
            if tool_spec is None:
                raise ValueError(f"Unknown task tool: {tool_name}")
            normalized_steps.append((tool_name, args_json, tool_spec.retry_policy.value))
        task_id = uuid.uuid4().hex
        now = time.time()
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "INSERT INTO tasks (task_id, session_id, command_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (task_id, session_id, command_id, "pending", now, now),
                )
                for position, (tool_name, args_json, retry_policy) in enumerate(normalized_steps):
                    conn.execute(
                        "INSERT INTO task_steps (task_id, position, tool_name, args_json, status, retry_policy) VALUES (?, ?, ?, ?, ?, ?)",
                        (task_id, position, tool_name, args_json, "pending", retry_policy),
                    )
        return self.get(task_id, session_id=session_id)

    def get(self, task_id: str, *, session_id: str | None = None) -> TaskRecord | None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            query = "SELECT * FROM tasks WHERE task_id = ?"
            params: tuple[Any, ...] = (task_id,)
            if session_id is not None:
                query += " AND session_id = ?"
                params = (task_id, session_id)
            task = conn.execute(query, params).fetchone()
            if task is None:
                return None
            rows = conn.execute(
                "SELECT * FROM task_steps WHERE task_id = ? ORDER BY position ASC", (task_id,)
            ).fetchall()
        return TaskRecord(
            task_id=task["task_id"],
            session_id=task["session_id"],
            command_id=task["command_id"],
            status=task["status"],
            created_at=task["created_at"],
            updated_at=task["updated_at"],
            steps=tuple(
                TaskStepRecord(
                    position=row["position"],
                    tool_name=row["tool_name"],
                    args=json.loads(row["args_json"]),
                    status=row["status"],
                    result=json.loads(row["result_json"]) if row["result_json"] else None,
                    retry_policy=row["retry_policy"],
                    attempt_count=row["attempt_count"],
                    execution_id=row["execution_id"],
                    started_at=row["started_at"],
                )
                for row in rows
            ),
        )

    def list(self, *, session_id: str, limit: int = 25) -> list[TaskRecord]:
        with self._lock, contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT task_id FROM tasks WHERE session_id = ? ORDER BY updated_at DESC LIMIT ?",
                (session_id, max(1, min(limit, 100))),
            ).fetchall()
        return [task for row in rows if (task := self.get(row["task_id"], session_id=session_id))]

    def set_task_status(self, task_id: str, status: str) -> None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ?",
                    (status, time.time(), task_id),
                )

    def claim_step(self, task_id: str, position: int) -> str | None:
        now = time.time()
        with self._lock, contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT status, execution_id FROM task_steps WHERE task_id = ? AND position = ?",
                (task_id, position),
            ).fetchone()
            if current is None or current["status"] != "pending":
                conn.rollback()
                return None
            execution_id = current["execution_id"] or uuid.uuid4().hex
            cursor = conn.execute(
                """UPDATE task_steps
                   SET status = 'executing', execution_id = ?, started_at = ?,
                       attempt_count = attempt_count + 1
                   WHERE task_id = ? AND position = ? AND status = 'pending'""",
                (execution_id, now, task_id, position),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                return None
            conn.execute(
                "UPDATE tasks SET status = 'running', updated_at = ? WHERE task_id = ?",
                (now, task_id),
            )
            conn.commit()
        return execution_id

    def mark_stale_execution_uncertain(
        self, task_id: str, position: int, *, stale_before: float
    ) -> bool:
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """UPDATE task_steps
                       SET status = 'uncertain'
                       WHERE task_id = ? AND position = ? AND status = 'executing'
                         AND started_at IS NOT NULL AND started_at <= ?""",
                    (task_id, position, stale_before),
                )
                if cursor.rowcount:
                    conn.execute(
                        "UPDATE tasks SET status = 'review_required', updated_at = ? WHERE task_id = ?",
                        (time.time(), task_id),
                    )
            return cursor.rowcount == 1

    def retry_uncertain_step(self, task_id: str, position: int) -> bool:
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """UPDATE task_steps
                       SET status = 'pending', started_at = NULL
                       WHERE task_id = ? AND position = ? AND status = 'uncertain'""",
                    (task_id, position),
                )
                if cursor.rowcount:
                    conn.execute(
                        "UPDATE tasks SET status = 'pending', updated_at = ? WHERE task_id = ?",
                        (time.time(), task_id),
                    )
            return cursor.rowcount == 1

    def complete_step(
        self,
        task_id: str,
        position: int,
        *,
        status: str,
        result: dict[str, Any],
        execution_id: str | None = None,
    ) -> None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                query = (
                    "UPDATE task_steps SET status = ?, result_json = ?, started_at = NULL "
                    "WHERE task_id = ? AND position = ?"
                )
                params: tuple[Any, ...] = (
                    status,
                    json.dumps(result, sort_keys=True),
                    task_id,
                    position,
                )
                if execution_id is not None:
                    query += " AND status = 'executing' AND execution_id = ?"
                    params += (execution_id,)
                cursor = conn.execute(query, params)
                if execution_id is not None and cursor.rowcount != 1:
                    raise RuntimeError("task_step_execution_lost")
                conn.execute(
                    "UPDATE tasks SET updated_at = ? WHERE task_id = ?", (time.time(), task_id)
                )

    def review_step(self, task_id: str, position: int, decision: str) -> bool:
        if decision == "retry":
            return self.retry_uncertain_step(task_id, position)
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                if decision == "accept_as_completed":
                    cursor = conn.execute(
                        """UPDATE task_steps
                           SET status = 'succeeded', result_json = ?, started_at = NULL
                           WHERE task_id = ? AND position = ? AND status = 'uncertain'""",
                        (
                            json.dumps({"status": "succeeded", "detail": "reviewed_as_completed"}),
                            task_id,
                            position,
                        ),
                    )
                    task_status = "pending"
                elif decision == "cancel":
                    cursor = conn.execute(
                        "UPDATE task_steps SET status = 'cancelled', started_at = NULL WHERE task_id = ? AND position = ? AND status = 'uncertain'",
                        (task_id, position),
                    )
                    conn.execute(
                        "UPDATE task_steps SET status = 'blocked' WHERE task_id = ? AND position > ? AND status = 'pending'",
                        (task_id, position),
                    )
                    task_status = "cancelled"
                else:
                    raise ValueError("Unknown task review decision")
                if cursor.rowcount:
                    conn.execute(
                        "UPDATE tasks SET status = ?, updated_at = ? WHERE task_id = ?",
                        (task_status, time.time(), task_id),
                    )
            return cursor.rowcount == 1

    def block_remaining(self, task_id: str, after_position: int) -> None:
        with self._lock, contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    "UPDATE task_steps SET status = 'blocked' WHERE task_id = ? AND position > ? AND status = 'pending'",
                    (task_id, after_position),
                )
                conn.execute(
                    "UPDATE tasks SET updated_at = ? WHERE task_id = ?", (time.time(), task_id)
                )
