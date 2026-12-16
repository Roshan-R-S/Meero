"""Shared authorization policy for deterministic and model-selected tools."""

from __future__ import annotations

from dataclasses import dataclass

import config

from .action_capabilities import EffectClass, get_action_capability
from .action_result import ActionStatus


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
        capability = get_action_capability(operation)
        if capability.effect == EffectClass.BROWSER_NAVIGATION:
            if not client_is_local:
                return AuthorizationDecision(
                    allowed=False,
                    status=ActionStatus.DENIED,
                    response="Opening the host browser is available only from the local machine.",
                    reason="local_request_required",
                )
            if not getattr(config, "LOCAL_DESKTOP_MODE", False) or getattr(
                config, "WEB_SAFE_MODE", True
            ):
                return AuthorizationDecision(
                    allowed=False,
                    status=ActionStatus.DENIED,
                    response="Host browser navigation is disabled in web-safe mode.",
                    reason="browser_host_open_disabled",
                )

        if capability.requires_local_request and not client_is_local:
            return AuthorizationDecision(
                allowed=False,
                status=ActionStatus.DENIED,
                response="Desktop control is available only from the local machine.",
                reason="local_request_required",
            )
        if capability.requires_desktop_mode and (
            not getattr(config, "LOCAL_DESKTOP_MODE", False)
            or getattr(config, "WEB_SAFE_MODE", True)
        ):
            return AuthorizationDecision(
                allowed=False,
                status=ActionStatus.DENIED,
                response="Desktop control is disabled. Enable LOCAL_DESKTOP_MODE to use that command.",
                reason="desktop_mode_disabled",
            )

        if requires_confirmation or capability.confirmation_required:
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
