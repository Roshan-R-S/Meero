"""Lifecycle state for one local voice turn.

The turn object is intentionally small and process-local: it coordinates the
HTTP stream, local inference, and desktop command pipeline without persisting
audio or spoken text.  A client disconnect or explicit interrupt only changes
the cancellation state; it never retries a command.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum

from core.action_result import CancellationToken


class VoiceTurnStage(str, Enum):
    CAPTURED = "captured"
    TRANSCRIBING = "transcribing"
    EXECUTING = "executing"
    SPEAKING = "speaking"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass
class VoiceTurn:
    """A cancellable, monotonic state machine for a single voice request."""

    command_id: str
    session_id: str
    client_identity: str
    started_at: float = field(default_factory=time.perf_counter)
    cancellation: CancellationToken = field(default_factory=CancellationToken)
    stage: VoiceTurnStage = VoiceTurnStage.CAPTURED
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def advance(self, stage: VoiceTurnStage) -> bool:
        """Move forward unless the turn has already been cancelled/completed."""
        with self._lock:
            if self.stage in {
                VoiceTurnStage.CANCELLED,
                VoiceTurnStage.COMPLETED,
                VoiceTurnStage.FAILED,
            }:
                return False
            self.stage = stage
            return True

    def cancel(self) -> None:
        with self._lock:
            self.cancellation.cancel()
            self.stage = VoiceTurnStage.CANCELLED

    def finish(self, *, failed: bool = False) -> None:
        with self._lock:
            if self.cancellation.is_cancelled():
                self.stage = VoiceTurnStage.CANCELLED
            else:
                self.stage = VoiceTurnStage.FAILED if failed else VoiceTurnStage.COMPLETED

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self.started_at) * 1000


class VoiceTurnRegistry:
    """Bounded registry used to target an explicit local interrupt safely."""

    def __init__(self, max_entries: int = 128):
        self.max_entries = max_entries
        self._turns: dict[tuple[str, str], VoiceTurn] = {}
        self._lock = threading.Lock()

    def start(self, *, command_id: str, session_id: str, client_identity: str) -> VoiceTurn:
        key = (session_id, command_id)
        with self._lock:
            if len(self._turns) >= self.max_entries:
                # Only live turns are kept, so dropping the oldest completed
                # record cannot revive or rerun a command.
                completed = next(
                    (
                        candidate
                        for candidate, turn in self._turns.items()
                        if turn.stage
                        in {
                            VoiceTurnStage.COMPLETED,
                            VoiceTurnStage.CANCELLED,
                            VoiceTurnStage.FAILED,
                        }
                    ),
                    None,
                )
                if completed is not None:
                    self._turns.pop(completed, None)
            turn = VoiceTurn(
                command_id=command_id,
                session_id=session_id,
                client_identity=client_identity,
            )
            self._turns[key] = turn
            return turn

    def cancel(self, *, command_id: str, session_id: str, client_identity: str) -> bool:
        with self._lock:
            turn = self._turns.get((session_id, command_id))
        if turn is None or turn.client_identity != client_identity:
            return False
        turn.cancel()
        return True

    def finish(self, turn: VoiceTurn, *, failed: bool = False) -> None:
        turn.finish(failed=failed)
        with self._lock:
            self._turns.pop((turn.session_id, turn.command_id), None)
