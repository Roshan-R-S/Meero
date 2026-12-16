"""In-memory, single-use approval records for consequential commands.

The records deliberately remain server-side. Clients receive only opaque,
short-lived tokens, never a command that they can alter before confirmation.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalRecord:
    token: str
    command: str
    session_id: str
    client_identity: str
    expires_at: float


class ApprovalStore:
    def __init__(self, ttl_seconds: float = 120.0, max_entries: int = 512):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max(1, max_entries)
        self._records: dict[str, ApprovalRecord] = {}
        self._lock = threading.Lock()

    def issue(self, *, command: str, session_id: str, client_identity: str) -> ApprovalRecord:
        now = time.monotonic()
        record = ApprovalRecord(
            token=secrets.token_urlsafe(32),
            command=command,
            session_id=session_id,
            client_identity=client_identity,
            expires_at=now + self.ttl_seconds,
        )
        with self._lock:
            self._remove_expired_locked(now)
            while len(self._records) >= self.max_entries:
                oldest_key = next(iter(self._records))
                del self._records[oldest_key]
            self._records[record.token] = record
        return record

    def consume(
        self,
        token: str,
        *,
        session_id: str,
        client_identity: str,
    ) -> ApprovalRecord | None:
        now = time.monotonic()
        with self._lock:
            self._remove_expired_locked(now)
            record = self._records.pop(token, None)
        if record is None:
            return None
        if record.session_id != session_id or record.client_identity != client_identity:
            return None
        return record

    def _remove_expired_locked(self, now: float) -> None:
        for token, record in tuple(self._records.items()):
            if record.expires_at <= now:
                del self._records[token]
