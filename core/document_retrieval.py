"""Bounded incremental SQLite FTS retrieval for configured local documents."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import config

_TOKEN_RE = re.compile(r"[\w-]{2,}", re.UNICODE)
_DEFAULT_SUFFIXES = {".md", ".txt", ".rst", ".py", ".json", ".yaml", ".yml", ".csv"}


def _document_files(root):
    """Prune junctions before walking them, including loops back into the root."""
    for folder, directories, files in os.walk(root):
        base = Path(folder)
        safe = []
        for name in sorted(directories):
            try:
                info = (base / name).lstat()
            except OSError:
                continue
            if (
                stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                continue
            safe.append(name)
        directories[:] = safe
        for name in sorted(files):
            yield base / name


@dataclass(frozen=True)
class RetrievedDocument:
    source: str
    excerpt: str
    score: float
    start_line: int = 1
    end_line: int = 1

    @property
    def citation(self) -> str:
        return f"{self.source}:{self.start_line}-{self.end_line}"


class LocalDocumentRetriever:
    """Maintain and query a bounded FTS5 index without rescanning unchanged content."""

    def __init__(self, roots: Iterable[str] | None = None, db_path: str | Path | None = None):
        configured = roots if roots is not None else getattr(config, "KNOWLEDGE_DOCUMENT_ROOTS", ())
        self.roots = tuple(
            Path(root).resolve() for root in configured if root and Path(root).is_dir()
        )
        self.db_path = Path(
            db_path
            or getattr(
                config, "KNOWLEDGE_INDEX_DB_PATH", Path(config.DATA_DIR) / "document_index.db"
            )
        )
        self._lock = threading.Lock()
        self.available = self._initialize()
        self.warning = None if self.available else "fts5_unavailable"

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _initialize(self) -> bool:
        try:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS indexed_documents (
                        id INTEGER PRIMARY KEY,
                        resolved_path TEXT NOT NULL UNIQUE,
                        root_path TEXT NOT NULL,
                        source TEXT NOT NULL,
                        modified_ns INTEGER NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        sha256 TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS document_chunks (
                        id INTEGER PRIMARY KEY,
                        document_id INTEGER NOT NULL,
                        source TEXT NOT NULL,
                        ordinal INTEGER NOT NULL,
                        start_line INTEGER NOT NULL,
                        end_line INTEGER NOT NULL,
                        content TEXT NOT NULL,
                        UNIQUE(document_id, ordinal),
                        FOREIGN KEY(document_id) REFERENCES indexed_documents(id) ON DELETE CASCADE
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts USING fts5(
                        content,
                        content='document_chunks',
                        content_rowid='id',
                        tokenize='unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS document_chunks_ai AFTER INSERT ON document_chunks BEGIN
                      INSERT INTO document_chunks_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS document_chunks_ad AFTER DELETE ON document_chunks BEGIN
                      INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
                      VALUES ('delete', old.id, old.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS document_chunks_au AFTER UPDATE ON document_chunks BEGIN
                      INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
                      VALUES ('delete', old.id, old.content);
                      INSERT INTO document_chunks_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                    """
                )
            return True
        except sqlite3.OperationalError as exc:
            if "fts5" in str(exc).lower() or "no such module" in str(exc).lower():
                return False
            raise

    def sync(self) -> None:
        if not self.available:
            return
        suffixes = {
            str(suffix).lower() if str(suffix).startswith(".") else f".{str(suffix).lower()}"
            for suffix in getattr(config, "KNOWLEDGE_ALLOWED_EXTENSIONS", _DEFAULT_SUFFIXES)
        }
        file_limit = max(0, int(getattr(config, "KNOWLEDGE_MAX_FILES", 250)))
        max_file_bytes = max(0, int(getattr(config, "KNOWLEDGE_MAX_FILE_BYTES", 512_000)))
        max_total_bytes = max(
            max_file_bytes,
            int(getattr(config, "KNOWLEDGE_MAX_TOTAL_BYTES", 25 * 1024 * 1024)),
        )
        discovered: dict[str, tuple[Path, Path, str, int, int]] = {}
        total_bytes = 0
        for root in self.roots:
            for candidate in _document_files(root):
                if len(discovered) >= file_limit:
                    break
                try:
                    if candidate.is_symlink() or not candidate.is_file():
                        continue
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(root)
                    stat = resolved.stat()
                except (OSError, ValueError):
                    continue
                if resolved.suffix.lower() not in suffixes or stat.st_size > max_file_bytes:
                    continue
                if total_bytes + stat.st_size > max_total_bytes:
                    continue
                source = str(resolved.relative_to(root)).replace("\\", "/")
                discovered[str(resolved)] = (root, resolved, source, stat.st_mtime_ns, stat.st_size)
                total_bytes += stat.st_size

        with self._lock, self._connect() as conn:
            existing = {
                row["resolved_path"]: row
                for row in conn.execute("SELECT * FROM indexed_documents").fetchall()
            }
            for removed in set(existing) - set(discovered):
                conn.execute("DELETE FROM indexed_documents WHERE resolved_path = ?", (removed,))

            for resolved_text, (
                root,
                resolved,
                source,
                modified_ns,
                size_bytes,
            ) in discovered.items():
                previous = existing.get(resolved_text)
                if (
                    previous is not None
                    and previous["modified_ns"] == modified_ns
                    and previous["size_bytes"] == size_bytes
                ):
                    continue
                try:
                    raw = resolved.read_bytes()
                    if b"\x00" in raw:
                        continue
                    text = raw.decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                digest = hashlib.sha256(raw).hexdigest()
                if previous is None:
                    cursor = conn.execute(
                        """INSERT INTO indexed_documents
                           (resolved_path, root_path, source, modified_ns, size_bytes, sha256)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (resolved_text, str(root), source, modified_ns, size_bytes, digest),
                    )
                    document_id = int(cursor.lastrowid)
                else:
                    document_id = int(previous["id"])
                    conn.execute(
                        "DELETE FROM document_chunks WHERE document_id = ?", (document_id,)
                    )
                    conn.execute(
                        """UPDATE indexed_documents
                           SET root_path = ?, source = ?, modified_ns = ?, size_bytes = ?, sha256 = ?
                           WHERE id = ?""",
                        (str(root), source, modified_ns, size_bytes, digest, document_id),
                    )
                for ordinal, (start_line, end_line, content) in enumerate(self._chunks(text)):
                    conn.execute(
                        """INSERT INTO document_chunks
                           (document_id, source, ordinal, start_line, end_line, content)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (document_id, source, ordinal, start_line, end_line, content),
                    )

    @staticmethod
    def _chunks(text: str) -> list[tuple[int, int, str]]:
        max_chars = max(256, int(getattr(config, "KNOWLEDGE_CHUNK_CHARS", 2400)))
        lines = text.splitlines()
        chunks: list[tuple[int, int, str]] = []
        current: list[str] = []
        start = 1
        size = 0
        for number, line in enumerate(lines, 1):
            added = len(line) + 1
            if current and size + added > max_chars:
                chunks.append((start, number - 1, "\n".join(current)))
                current = []
                start = number
                size = 0
            current.append(line)
            size += added
        if current:
            chunks.append((start, len(lines), "\n".join(current)))
        return chunks

    def search(
        self, query: str, *, limit: int = 3, char_budget: int | None = None
    ) -> list[RetrievedDocument]:
        if not self.available:
            return []
        tokens = [token.casefold() for token in _TOKEN_RE.findall(query)][:20]
        if not tokens:
            return []
        self.sync()
        fts_query = " OR ".join(f'"{token.replace(chr(34), chr(34) * 2)}"' for token in tokens)
        bounded_limit = max(1, min(int(limit), 10))
        budget = int(char_budget or getattr(config, "KNOWLEDGE_RESULT_CHAR_BUDGET", 1800))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT chunks.source, chunks.start_line, chunks.end_line, chunks.content,
                          bm25(document_chunks_fts) AS rank
                   FROM document_chunks_fts
                   JOIN document_chunks AS chunks ON chunks.id = document_chunks_fts.rowid
                   WHERE document_chunks_fts MATCH ?
                   ORDER BY rank ASC, chunks.source ASC, chunks.ordinal ASC
                   LIMIT ?""",
                (fts_query, bounded_limit * 3),
            ).fetchall()
        selected: list[RetrievedDocument] = []
        used = 0
        per_result = max(200, budget // bounded_limit)
        for row in rows:
            excerpt = " ".join(row["content"].split())[:per_result]
            if selected and used + len(excerpt) > budget:
                break
            selected.append(
                RetrievedDocument(
                    source=row["source"],
                    excerpt=excerpt,
                    score=-float(row["rank"]),
                    start_line=int(row["start_line"]),
                    end_line=int(row["end_line"]),
                )
            )
            used += len(excerpt)
            if len(selected) >= bounded_limit:
                break
        return selected

    def refresh_and_query(self, query: str, *, limit: int = 5) -> list[RetrievedDocument]:
        """Refresh indexed allowlisted roots if needed and return cited snippets."""
        return self.search(query, limit=limit)
