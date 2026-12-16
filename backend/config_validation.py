"""Fail-closed validation for security-sensitive runtime combinations."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

_PLACEHOLDER_KEYS = {
    "change-this-local-key",
    "replace-with-a-random-local-key",
    "changeme",
}


def runtime_config_errors(settings: Any) -> list[str]:
    errors: list[str] = []
    auth_mode = str(getattr(settings, "AUTH_MODE", "api_key") or "api_key").lower()
    if auth_mode not in {"api_key", "session"}:
        errors.append("unsupported_auth_mode")
    key = str(getattr(settings, "MEERO_API_KEY", "") or "").strip()
    protected = bool(
        getattr(settings, "REQUIRE_API_KEY", False) or getattr(settings, "PROTECT_METRICS", False)
    )
    if auth_mode == "api_key":
        if protected and not key:
            errors.append("api_key_required_but_missing")
        elif key and key.lower() in _PLACEHOLDER_KEYS:
            errors.append("api_key_uses_placeholder")
    elif auth_mode == "session":
        password_hash = str(getattr(settings, "AUTH_PASSWORD_HASH", "") or "")
        if not password_hash.startswith("$argon2id$"):
            errors.append("session_password_hash_must_be_argon2id")
        try:
            ttl = float(getattr(settings, "AUTH_SESSION_TTL_SECONDS", 0))
        except (TypeError, ValueError):
            ttl = 0.0
        if ttl <= 0:
            errors.append("session_ttl_must_be_positive")
        public_url = str(getattr(settings, "PUBLIC_URL", "") or "")
        parsed = urlsplit(public_url)
        if parsed.scheme != "https" or not parsed.hostname:
            errors.append("session_auth_requires_https_public_url")
        if not bool(getattr(settings, "AUTH_COOKIE_SECURE", True)):
            errors.append("session_cookie_must_be_secure")
        origins = tuple(getattr(settings, "CORS_ORIGINS", ()))
        if not origins or any(
            "*" in origin or urlsplit(origin).scheme != "https" or not urlsplit(origin).hostname
            for origin in origins
        ):
            errors.append("session_auth_requires_exact_https_origins")
        if not bool(getattr(settings, "PROTECT_METRICS", False)):
            errors.append("session_auth_requires_protected_metrics")

    desktop = bool(getattr(settings, "LOCAL_DESKTOP_MODE", False))
    web_safe = bool(getattr(settings, "WEB_SAFE_MODE", True))
    if desktop and web_safe:
        errors.append("desktop_mode_conflicts_with_web_safe_mode")
    if desktop and not getattr(settings, "APP_LAUNCH_ALLOWLIST", ()):
        errors.append("desktop_launch_allowlist_missing")
    if desktop and not getattr(settings, "APP_CLOSE_ALLOWLIST", ()):
        errors.append("desktop_close_allowlist_missing")
    if desktop and auth_mode == "session":
        errors.append("desktop_mode_cannot_use_network_session_auth")
    return errors


def validate_runtime_config(settings: Any) -> None:
    errors = runtime_config_errors(settings)
    if errors:
        raise RuntimeError("Unsafe Meero configuration: " + ", ".join(errors))
