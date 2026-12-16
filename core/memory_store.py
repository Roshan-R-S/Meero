"""Session-scoped local conversation history with transactional migrations."""

from __future__ import annotations

import os
import sqlite3
import threading
from typing import List, Tuple

import config

DB_PATH = os.path.abspath(
    os.environ.get("MEMORY_DB_PATH", os.path.join(config.DATA_DIR, "conversation.db"))
)
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

_SCHEMA_VERSION = 2
_DEFAULT_SESSION_ID = "default"
_thread_local = threading.local()
_initialized_dbs: set[str] = set()
_init_lock = threading.Lock()


def _session_id(value: str | None) -> str:
    session_id = (value or _DEFAULT_SESSION_ID).strip()
    if not session_id or len(session_id) > 128:
        raise ValueError("session_id must contain between 1 and 128 characters")
    return session_id


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,)
        ).fetchone()
        is not None
    )


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})")}


def _initialize_schema(conn: sqlite3.Connection) -> None:
    """Upgrade atomically before creating any index that uses new columns."""
    conn.execute("BEGIN")
    try:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL DEFAULT 'default',
                query TEXT,
                response TEXT,
                ts DATETIME DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        if "session_id" not in _table_columns(conn, "history"):
            conn.execute(
                "ALTER TABLE history ADD COLUMN session_id TEXT NOT NULL DEFAULT 'default'"
            )

        if not _table_exists(conn, "memory_summary"):
            conn.execute(
                """CREATE TABLE memory_summary (
                    session_id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )"""
            )
        elif "session_id" not in _table_columns(conn, "memory_summary"):
            # Preserve the sole legacy summary as the default session before
            # replacing the singleton table with a session-scoped equivalent.
            conn.execute("ALTER TABLE memory_summary RENAME TO memory_summary_legacy")
            conn.execute(
                """CREATE TABLE memory_summary (
                    session_id TEXT PRIMARY KEY,
                    summary TEXT NOT NULL,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            legacy = conn.execute(
                "SELECT summary, updated_at FROM memory_summary_legacy WHERE id = 1"
            ).fetchone()
            if legacy:
                conn.execute(
                    "INSERT INTO memory_summary (session_id, summary, updated_at) VALUES (?, ?, ?)",
                    (_DEFAULT_SESSION_ID, legacy[0], legacy[1]),
                )
            conn.execute("DROP TABLE memory_summary_legacy")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_id ON history(id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_session_id ON history(session_id, id)")
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _get_conn() -> sqlite3.Connection:
    """Return one reusable per-thread connection for the configured database."""
    conn = getattr(_thread_local, "conn", None)
    cached_path = getattr(_thread_local, "db_path", None)
    if conn is not None and cached_path == DB_PATH:
        try:
            conn.execute("SELECT 1")
            return conn
        except sqlite3.Error:
            pass

    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        pass
    with _init_lock:
        if DB_PATH not in _initialized_dbs:
            _initialize_schema(conn)
            _initialized_dbs.add(DB_PATH)
    _thread_local.conn = conn
    _thread_local.db_path = DB_PATH
    return conn


def append(
    query: str,
    response: str,
    max_interactions: int | None = None,
    summarizer=None,
    *,
    session_id: str = _DEFAULT_SESSION_ID,
) -> None:
    session_id = _session_id(session_id)
    conn = _get_conn()
    conn.execute(
        "INSERT INTO history (session_id, query, response) VALUES (?, ?, ?)",
        (session_id, query, response),
    )
    conn.commit()
    if max_interactions is not None:
        _prune_conn(
            conn, max_interactions=max_interactions, summarizer=summarizer, session_id=session_id
        )


def last(n: int = 10, *, session_id: str = _DEFAULT_SESSION_ID) -> List[Tuple[str, str]]:
    session_id = _session_id(session_id)
    rows = (
        _get_conn()
        .execute(
            "SELECT query, response FROM history WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, n),
        )
        .fetchall()
    )
    return list(reversed(rows))


def count(*, session_id: str | None = None) -> int:
    conn = _get_conn()
    if session_id is None:
        return int(conn.execute("SELECT COUNT(*) FROM history").fetchone()[0])
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM history WHERE session_id = ?", (_session_id(session_id),)
        ).fetchone()[0]
    )


def get_summary(*, session_id: str = _DEFAULT_SESSION_ID) -> str:
    return get_summary_from_conn(_get_conn(), session_id=session_id)


def update_summary(summary: str, conn=None, *, session_id: str = _DEFAULT_SESSION_ID) -> None:
    session_id = _session_id(session_id)
    conn = conn or _get_conn()
    conn.execute(
        """INSERT INTO memory_summary (session_id, summary, updated_at)
           VALUES (?, ?, CURRENT_TIMESTAMP)
           ON CONFLICT(session_id) DO UPDATE SET
             summary = excluded.summary,
             updated_at = excluded.updated_at""",
        (session_id, summary),
    )
    conn.commit()


def summarize_turns(
    turns: List[Tuple[str, str]], existing_summary: str = "", max_chars: int = 1200
) -> str:
    fragments = [existing_summary.strip()] if existing_summary.strip() else []
    for query, response in turns:
        fragments.append(f"User: {query} | Meero: {response}")
    summary = " ".join(fragments)
    if len(summary) <= max_chars:
        return summary
    truncated = summary[-(max_chars + 100) :]
    for sep in (". ", "! ", "? ", "| "):
        idx = truncated.find(sep)
        if 0 <= idx < 100:
            return truncated[idx + len(sep) :]
    return truncated[-max_chars:].lstrip()


def prune(
    max_interactions: int = 20, summarizer=None, *, session_id: str = _DEFAULT_SESSION_ID
) -> int:
    return _prune_conn(
        _get_conn(),
        max_interactions=max_interactions,
        summarizer=summarizer,
        session_id=_session_id(session_id),
    )


def _prune_conn(conn, max_interactions: int, summarizer, session_id: str) -> int:
    if max_interactions < 1:
        raise ValueError("max_interactions must be at least 1")
    count = conn.execute(
        "SELECT COUNT(*) FROM history WHERE session_id = ?", (session_id,)
    ).fetchone()[0]
    overflow = count - max_interactions
    if overflow <= 0:
        return 0
    rows = conn.execute(
        "SELECT id, query, response FROM history WHERE session_id = ? ORDER BY id ASC LIMIT ?",
        (session_id, overflow),
    ).fetchall()
    turns = [(query, response) for _row_id, query, response in rows]
    summary_fn = summarizer or summarize_turns
    new_summary = summary_fn(turns, get_summary_from_conn(conn, session_id=session_id))
    update_summary(new_summary, conn=conn, session_id=session_id)
    conn.executemany("DELETE FROM history WHERE id = ?", [(row[0],) for row in rows])
    conn.commit()
    return len(rows)


def get_summary_from_conn(conn, *, session_id: str = _DEFAULT_SESSION_ID) -> str:
    row = conn.execute(
        "SELECT summary FROM memory_summary WHERE session_id = ?", (_session_id(session_id),)
    ).fetchone()
    return row[0] if row else ""


def clear(*, session_id: str = _DEFAULT_SESSION_ID) -> None:
    session_id = _session_id(session_id)
    conn = _get_conn()
    conn.execute("DELETE FROM history WHERE session_id = ?", (session_id,))
    conn.execute("DELETE FROM memory_summary WHERE session_id = ?", (session_id,))
    conn.commit()


def export(
    limit: int | None = None, offset: int = 0, *, session_id: str = _DEFAULT_SESSION_ID
) -> dict:
    session_id = _session_id(session_id)
    conn = _get_conn()
    query = "SELECT id, query, response, ts FROM history WHERE session_id = ? ORDER BY id ASC"
    params: list[object] = [session_id]
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        params.extend((limit, max(0, offset)))
    rows = conn.execute(query, params).fetchall()
    return {
        "history": [
            {"id": row[0], "query": row[1], "response": row[2], "ts": row[3]} for row in rows
        ],
        "summary": get_summary_from_conn(conn, session_id=session_id),
    }
