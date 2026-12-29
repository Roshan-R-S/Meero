"""Central capability metadata for deterministic routes and local tools."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class EffectClass(str, Enum):
    PURE_LOCAL_READ = "pure_local_read"
    NETWORK_READ = "network_read"
    BROWSER_NAVIGATION = "browser_navigation"
    DESKTOP_CONTROL = "desktop_control"
    LOCAL_PERSISTENT_EFFECT = "local_persistent_effect"
    DESTRUCTIVE = "destructive"


class RetryPolicy(str, Enum):
    RETRY_ONCE = "retry_once"
    IDEMPOTENCY_KEY = "idempotency_key"
    MANUAL_REVIEW = "manual_review"


@dataclass(frozen=True)
class ActionCapabilitySpec:
    operation: str
    effect: EffectClass
    requires_local_request: bool = False
    requires_desktop_mode: bool = False
    confirmation_required: bool = False
    allowlist_setting: str | None = None
    model_exposed: bool = False
    retry_policy: RetryPolicy = RetryPolicy.RETRY_ONCE

    @property
    def risk_tier(self) -> str:
        if self.effect in {EffectClass.PURE_LOCAL_READ, EffectClass.NETWORK_READ}:
            return "low"
        if self.effect in {EffectClass.BROWSER_NAVIGATION, EffectClass.LOCAL_PERSISTENT_EFFECT}:
            return "medium"
        return "high"


ACTION_CAPABILITIES: dict[str, ActionCapabilitySpec] = {
    "pure_read": ActionCapabilitySpec("pure_read", EffectClass.PURE_LOCAL_READ),
    "network_read": ActionCapabilitySpec(
        "network_read", EffectClass.NETWORK_READ, retry_policy=RetryPolicy.RETRY_ONCE
    ),
    "browser_navigation": ActionCapabilitySpec(
        "browser_navigation",
        EffectClass.BROWSER_NAVIGATION,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "open_app": ActionCapabilitySpec(
        "open_app",
        EffectClass.DESKTOP_CONTROL,
        requires_local_request=True,
        requires_desktop_mode=True,
        allowlist_setting="APP_LAUNCH_ALLOWLIST",
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "close_app": ActionCapabilitySpec(
        "close_app",
        EffectClass.DESTRUCTIVE,
        requires_local_request=True,
        requires_desktop_mode=True,
        confirmation_required=True,
        allowlist_setting="APP_CLOSE_ALLOWLIST",
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "set_volume": ActionCapabilitySpec(
        "set_volume",
        EffectClass.DESKTOP_CONTROL,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "media_control": ActionCapabilitySpec(
        "media_control",
        EffectClass.DESKTOP_CONTROL,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "schedule_reminder": ActionCapabilitySpec(
        "schedule_reminder",
        EffectClass.LOCAL_PERSISTENT_EFFECT,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=True,
        retry_policy=RetryPolicy.IDEMPOTENCY_KEY,
    ),
    "window_action": ActionCapabilitySpec(
        "window_action",
        EffectClass.DESKTOP_CONTROL,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "folder_shortcut": ActionCapabilitySpec(
        "folder_shortcut",
        EffectClass.DESKTOP_CONTROL,
        requires_local_request=True,
        requires_desktop_mode=True,
        model_exposed=False,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "take_screenshot": ActionCapabilitySpec(
        "take_screenshot",
        EffectClass.DESTRUCTIVE,
        requires_local_request=True,
        requires_desktop_mode=True,
        confirmation_required=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "lock_screen": ActionCapabilitySpec(
        "lock_screen",
        EffectClass.DESTRUCTIVE,
        requires_local_request=True,
        requires_desktop_mode=True,
        confirmation_required=True,
        model_exposed=True,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
    "empty_recycle_bin": ActionCapabilitySpec(
        "empty_recycle_bin",
        EffectClass.DESTRUCTIVE,
        requires_local_request=True,
        requires_desktop_mode=True,
        confirmation_required=True,
        model_exposed=False,
        retry_policy=RetryPolicy.MANUAL_REVIEW,
    ),
}


def get_action_capability(operation: str | None) -> ActionCapabilitySpec:
    return ACTION_CAPABILITIES.get(operation or "pure_read", ACTION_CAPABILITIES["pure_read"])
