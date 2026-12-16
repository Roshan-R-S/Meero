"""Local-first safety checks applied before deterministic actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import config
from core.action_capabilities import EffectClass
from core.action_policy import ActionAuthorizationPolicy
from core.actions import Actions
from core.actions_routing import RouteMatch

from .execution_context import ExecutionContext


@dataclass(frozen=True)
class SafetyDecision:
    allowed: bool
    action_status: str = "blocked"
    response: str = ""
    reason: Optional[str] = None
    pending_command: Optional[str] = None
    suggested_action: Optional[dict[str, str]] = None


class SafetyPolicy:
    def __init__(self, authorization_policy: ActionAuthorizationPolicy | None = None):
        self.authorization_policy = authorization_policy or ActionAuthorizationPolicy()

    def evaluate(
        self,
        context: ExecutionContext,
        actions: Actions,
        route_match: RouteMatch | None = None,
    ) -> SafetyDecision:
        if route_match is None:
            return SafetyDecision(allowed=True)

        capability = route_match.capability
        if capability.effect == EffectClass.BROWSER_NAVIGATION and (
            getattr(config, "WEB_SAFE_MODE", True)
            or not getattr(config, "LOCAL_DESKTOP_MODE", False)
        ):
            suggested_action = actions.suggested_browser_action(route_match)
            if suggested_action is None:
                return SafetyDecision(
                    allowed=False,
                    action_status="denied",
                    response="That browser destination is not allowed.",
                    reason="browser_destination_not_allowed",
                )
            return SafetyDecision(
                allowed=False,
                action_status="succeeded",
                response=f"Use the link below to {suggested_action['label']}.",
                reason="browser_user_gesture_required",
                suggested_action=suggested_action,
            )

        needs_confirmation = capability.confirmation_required or actions._requires_confirmation(
            context.routing_text
        )
        decision = self.authorization_policy.authorize(
            capability.operation,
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
