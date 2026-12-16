"""Bounded, privacy-safe request deduplication for command submissions."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from backend.schemas import CommandOutcome


@dataclass(frozen=True)
class _CachedOutcome:
    outcome: CommandOutcome
    expires_at: float


class CommandRegistry:
    """Reserve command IDs and cache their result without storing raw text."""

    def __init__(self, ttl_seconds: float = 300.0, max_entries: int = 256):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._completed: dict[tuple[str, str], _CachedOutcome] = {}
        self._running: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    def reserve(self, *, session_id: str, command_id: str) -> CommandOutcome | None:
        key = (session_id, command_id)
        now = time.monotonic()
        with self._lock:
            self._remove_expired_locked(now)
            cached = self._completed.get(key)
            if cached is not None:
                return cached.outcome
            if key in self._running:
                return CommandOutcome(
                    response="That command is already running.",
                    action_status="in_progress",
                    metadata={
                        "engine": "command_registry",
                        "fallback_reason": "duplicate_in_flight",
                    },
                )
            if len(self._running) + len(self._completed) >= self.max_entries:
                if self._completed:
                    oldest_key = next(iter(self._completed))
                    del self._completed[oldest_key]
                else:
                    return CommandOutcome(
                        response="The command queue is full. Please try again shortly.",
                        action_status="failed",
                        sentiment="negative",
                        metadata={"engine": "command_registry", "fallback_reason": "registry_full"},
                    )
            self._running.add(key)
        return None

    def complete(self, *, session_id: str, command_id: str, outcome: CommandOutcome) -> None:
        key = (session_id, command_id)
        with self._lock:
            self._running.discard(key)
            self._completed[key] = _CachedOutcome(
                outcome=outcome,
                expires_at=time.monotonic() + self.ttl_seconds,
            )

    def abandon(self, *, session_id: str, command_id: str) -> None:
        with self._lock:
            self._running.discard((session_id, command_id))

    def _remove_expired_locked(self, now: float) -> None:
        for key, cached in tuple(self._completed.items()):
            if cached.expires_at <= now:
                del self._completed[key]
