"""Typed action results and cooperative cancellation for Meero actions."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionStatus(str, Enum):
    """Every action must report one of these outcomes."""

    SUCCEEDED = "succeeded"
    DENIED = "denied"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    CLARIFY = "clarify"


@dataclass(frozen=True)
class ActionResult:
    """Typed outcome returned by every action handler.

    The ``spoken`` field holds the user-facing text that the orchestrator will
    pass to TTS.  The ``detail`` field is for internal logging only.
    """

    status: ActionStatus
    spoken: str
    detail: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == ActionStatus.SUCCEEDED


# Sentinel used when no deterministic route matches and the request should
# be forwarded to the neural-net / LLM fallback pipeline.
FALLBACK_RESULT = ActionResult(
    status=ActionStatus.UNSUPPORTED,
    spoken="",
    detail="no_deterministic_route",
)

ACTION_TIMEOUT_RESULT = ActionResult(
    status=ActionStatus.TIMED_OUT,
    spoken="The desktop action timed out.",
    detail="desktop_subprocess_timeout",
)

ACTION_CANCELLED_RESULT = ActionResult(
    status=ActionStatus.CANCELLED,
    spoken="Action cancelled.",
    detail="user_cancelled",
)


class ActionCancelled(Exception):
    """Raised when an action's cancellation token is set."""


class CancellationToken:
    """Cooperative cancellation signal for action threads.

    Pass to action handlers so they can check for cancellation at safe
    checkpoints.  The orchestrator sets the token when a timeout fires or
    the user interrupts.
    """

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        """Raise :class:`ActionCancelled` if the token has been set."""
        if self._event.is_set():
            raise ActionCancelled()
