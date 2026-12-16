"""Single-use approvals bound to a local perception or workflow subject."""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class ScopedApproval:
    token: str
    scope: str
    subject: str
    session_id: str
    client_identity: str
    task_id: str | None
    expires_at: float


class ScopedApprovalStore:
    """Keep approval state server-side and consume it exactly once."""

    def __init__(self, ttl_seconds: float = 60.0, max_entries: int = 512) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max(1, max_entries)
        self._records: dict[str, ScopedApproval] = {}
        self._lock = threading.Lock()

    def issue(
        self,
        *,
        scope: str,
        subject: str,
        session_id: str,
        client_identity: str,
        task_id: str | None = None,
    ) -> ScopedApproval:
        if not scope or not subject or not session_id or len(subject) > 1_000:
            raise ValueError("invalid_approval_subject")
        now = time.monotonic()
        approval = ScopedApproval(
            token=secrets.token_urlsafe(32),
            scope=scope,
            subject=subject,
            session_id=session_id,
            client_identity=client_identity,
            task_id=task_id,
            expires_at=now + self.ttl_seconds,
        )
        with self._lock:
            self._remove_expired_locked(now)
            while len(self._records) >= self.max_entries:
                oldest_key = next(iter(self._records))
                del self._records[oldest_key]
            self._records[approval.token] = approval
        return approval

    def consume(
        self,
        token: str,
        *,
        scope: str,
        subject: str,
        session_id: str,
        client_identity: str,
        task_id: str | None = None,
    ) -> ScopedApproval | None:
        now = time.monotonic()
        with self._lock:
            self._remove_expired_locked(now)
            approval = self._records.pop(token, None)
        if approval is None:
            return None
        if (
            approval.scope != scope
            or approval.subject != subject
            or approval.session_id != session_id
            or approval.client_identity != client_identity
            or approval.task_id != task_id
        ):
            return None
        return approval

    def _remove_expired_locked(self, now: float) -> None:
        for token, approval in tuple(self._records.items()):
            if approval.expires_at <= now:
                del self._records[token]
