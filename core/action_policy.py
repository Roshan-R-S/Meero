"""Shared authorization policy for deterministic and model-selected tools."""

from __future__ import annotations

from dataclasses import dataclass

import config

from .action_result import ActionStatus


DESKTOP_TOOLS = frozenset(
    {
        "open_app",
        "close_app",
        "set_volume",
        "media_control",
        "schedule_reminder",
        "window_action",
        "take_screenshot",
        "lock_screen",
    }
)
CONFIRMATION_REQUIRED_TOOLS = frozenset({"close_app", "lock_screen", "take_screenshot", "empty_recycle_bin"})


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    status: ActionStatus | None = None
    response: str = ""
    reason: str | None = None
    confirmation_required: bool = False


class ActionAuthorizationPolicy:
    """Apply the same local-only and approval checks to every tool call."""

    def authorize(
        self,
        operation: str | None,
        *,
        client_is_local: bool,
        confirmed: bool = False,
        requires_confirmation: bool = False,
        model_generated: bool = False,
    ) -> AuthorizationDecision:
        if operation in DESKTOP_TOOLS:
            if not client_is_local:
                return AuthorizationDecision(
                    allowed=False,
                    status=ActionStatus.DENIED,
                    response="Desktop control is available only from the local machine.",
                    reason="local_request_required",
                )
            if not getattr(config, "LOCAL_DESKTOP_MODE", False) or getattr(
                config, "WEB_SAFE_MODE", True
            ):
                return AuthorizationDecision(
                    allowed=False,
                    status=ActionStatus.DENIED,
                    response="Desktop control is disabled. Enable LOCAL_DESKTOP_MODE to use that command.",
                    reason="desktop_mode_disabled",
                )

        if requires_confirmation or operation in CONFIRMATION_REQUIRED_TOOLS:
            if confirmed:
                return AuthorizationDecision(allowed=True)
            # A tool call emitted by a model cannot create and consume its own
            # approval. The user must issue a separately confirmed command.
            if model_generated:
                return AuthorizationDecision(
                    allowed=False,
                    status=ActionStatus.DENIED,
                    response="For safety, I need an explicit confirmed command before I can perform that action.",
                    reason="model_confirmation_required",
                )
            return AuthorizationDecision(
                allowed=False,
                status=ActionStatus.CLARIFY,
                response="This action may delete data or change system settings. Say yes to continue or no to cancel.",
                reason="confirmation_required",
                confirmation_required=True,
            )

        return AuthorizationDecision(allowed=True)
