"""Local-first safety checks applied before deterministic actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.action_policy import ActionAuthorizationPolicy
from core.actions import Actions

from .execution_context import ExecutionContext

DESKTOP_COMMAND_MATCHERS = (
    "_match_volume",
    "_match_scroll",
    "_match_tab",
    "_match_open_app",
    "_match_close_app",
    "_match_screenshot",
    "_match_media_control",
    "_match_window_management",
    "_match_folder_shortcut",
    "_match_quick_system",
)


@dataclass(frozen=True)
class SafetyDecision:
    allowed: bool
    action_status: str = "blocked"
    response: str = ""
    reason: Optional[str] = None
    pending_command: Optional[str] = None


class SafetyPolicy:
    _MATCHER_TO_OPERATION = {
        "_match_volume": "set_volume",
        "_match_scroll": "window_action",
        "_match_tab": "window_action",
        "_match_open_app": "open_app",
        "_match_close_app": "close_app",
        "_match_screenshot": "take_screenshot",
        "_match_media_control": "media_control",
        "_match_window_management": "window_action",
        "_match_folder_shortcut": "open_app",
        "_match_quick_system": "lock_screen",
    }

    def __init__(self, authorization_policy: ActionAuthorizationPolicy | None = None):
        self.authorization_policy = authorization_policy or ActionAuthorizationPolicy()

    @classmethod
    def _desktop_operation(cls, query: str, actions: Actions) -> str | None:
        for matcher_name in DESKTOP_COMMAND_MATCHERS:
            matcher = getattr(actions, matcher_name, None)
            if matcher and matcher(query):
                return cls._MATCHER_TO_OPERATION[matcher_name]
        return None

    def evaluate(self, context: ExecutionContext, actions: Actions) -> SafetyDecision:
        operation = self._desktop_operation(context.routing_text, actions)
        # Only concrete desktop candidates can request approval. A conceptual
        # question containing a sensitive word must continue to fallback.
        needs_confirmation = bool(operation and actions._requires_confirmation(context.routing_text))
        decision = self.authorization_policy.authorize(
            operation,
            client_is_local=context.client_is_local,
            confirmed=context.confirm,
            requires_confirmation=needs_confirmation,
        )
        if decision.allowed:
            return SafetyDecision(allowed=True)
        if decision.confirmation_required:
            return SafetyDecision(
                allowed=False,
                action_status="confirmation_required",
                response=decision.response,
                reason=decision.reason,
                pending_command=context.raw_text,
            )
        return SafetyDecision(
            allowed=False,
            action_status=(decision.status.value if decision.status else "denied"),
            response=decision.response,
            reason=decision.reason,
        )
