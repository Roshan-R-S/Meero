"""Deterministic release-readiness report without loading heavyweight models."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import config
from backend.config_validation import runtime_config_errors

from .release_manifest import verify_manifest


def _writable(directory: str | Path) -> bool:
    path = Path(directory)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".meero-write-probe"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def _profile_name(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    return "development"


def collect_capabilities(profile: str | None = None) -> dict[str, Any]:
    profile = _profile_name(profile)
    data_dir = Path(config.DATA_DIR)
    llm_path = Path(config.LLM_MODEL_PATH)
    model_manifest = Path(
        getattr(config, "MODEL_RELEASE_MANIFEST_PATH", "")
        or (Path(config.MODEL_DIR) / "manifest.json" if config.MODEL_ENFORCE_MANIFEST else "")
    )
    model_errors: list[str] | None = None
    if model_manifest.is_file():
        model_errors = verify_manifest(model_manifest, model_manifest.parent)

    report = {
        "profile": profile,
        "application": {
            "python": sys.version.split()[0],
            "frozen": bool(getattr(sys, "frozen", False)),
        },
        "runtime_state": {"directory_writable": _writable(data_dir), "path": str(data_dir)},
        "local_models": {
            "llm_configured": bool(getattr(config, "USE_LLM", True)),
            "llm_present": llm_path.is_file(),
            "release_manifest_present": model_manifest.is_file(),
            "release_manifest_errors": model_errors,
        },
        "local_voice": {
            "vosk_module": importlib.util.find_spec("vosk") is not None,
            "piper_module": importlib.util.find_spec("piper") is not None,
        },
        "desktop": {
            "enabled": bool(
                getattr(config, "LOCAL_DESKTOP_MODE", False)
                and not getattr(config, "WEB_SAFE_MODE", True)
            ),
            "launch_allowlist_configured": bool(getattr(config, "APP_LAUNCH_ALLOWLIST", ())),
            "close_allowlist_configured": bool(getattr(config, "APP_CLOSE_ALLOWLIST", ())),
        },
        "privacy": {
            "audit_content_logging": bool(getattr(config, "AUDIT_LOG_COMMAND_TEXT", False))
        },
        "authentication": {
            "mode": getattr(config, "AUTH_MODE", "api_key"),
            "api_key_required": bool(getattr(config, "REQUIRE_API_KEY", False)),
            "api_key_configured": bool(getattr(config, "MEERO_API_KEY", "")),
            "session_password_configured": bool(getattr(config, "AUTH_PASSWORD_HASH", "")),
            "secure_cookie": bool(getattr(config, "AUTH_COOKIE_SECURE", True)),
            "metrics_protected": bool(getattr(config, "PROTECT_METRICS", False)),
            "rate_limit_fail_open": bool(getattr(config, "RATE_LIMIT_FAIL_OPEN", True)),
        },
        "perception": {
            "enabled": bool(getattr(config, "PERCEPTION_ENABLED", False)),
            "ocr_module": importlib.util.find_spec("pytesseract") is not None,
            "accessibility_module": importlib.util.find_spec("uiautomation") is not None,
        },
        "frontend": {
            "built": bool(
                (dist_dir := getattr(config, "FRONTEND_DIST_DIR", "")) and Path(dist_dir).is_dir()
            )
        },
    }
    report["errors"] = strict_failures(report, profile=profile)
    report["warnings"] = [] if report["frontend"]["built"] else ["frontend_not_built"]
    return report


def strict_failures(report: dict[str, Any], profile: str | None = None) -> list[str]:
    profile = _profile_name(profile or report.get("profile"))
    failures = []
    if profile in {"web_safe", "desktop", "voice", "network"}:
        failures.extend(runtime_config_errors(config))
    if not report["runtime_state"]["directory_writable"]:
        failures.append("runtime_state_not_writable")
    if report["privacy"]["audit_content_logging"]:
        failures.append("audit_content_logging_enabled")
    errors = report["local_models"]["release_manifest_errors"]
    if errors:
        failures.extend(errors)
    if report["local_models"]["llm_configured"] and not report["local_models"]["llm_present"]:
        failures.append("configured_llm_missing")
    if profile == "voice":
        from backend.voice.stt_service import STTService

        if config.VOICE_STT_PROVIDER == "vosk" and (
            not report["local_voice"]["vosk_module"]
            or not (STTService._resolve_vosk_model_path() / "am" / "final.mdl").is_file()
        ):
            failures.append("vosk_unavailable")
        if config.VOICE_TTS_PROVIDER == "xtts" and (
            not config.VOICE_CLONE_REFERENCE_AUDIOS or importlib.util.find_spec("TTS") is None
        ):
            failures.append("xtts_unavailable")
    if profile == "desktop":
        if not report["desktop"]["enabled"]:
            failures.append("desktop_mode_disabled")
        if not report["desktop"]["launch_allowlist_configured"]:
            failures.append("desktop_launch_allowlist_missing")
        if not report["desktop"]["close_allowlist_configured"]:
            failures.append("desktop_close_allowlist_missing")
    if profile == "network":
        auth = report["authentication"]
        if not auth["api_key_required"]:
            failures.append("network_authentication_not_required")
        if not auth["metrics_protected"]:
            failures.append("network_metrics_not_protected")
        if auth["rate_limit_fail_open"]:
            failures.append("network_rate_limit_fail_open")
    return list(dict.fromkeys(failures))
