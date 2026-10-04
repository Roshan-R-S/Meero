"""Deterministic release-readiness report without loading heavyweight models."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
from typing import Any

import config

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


def collect_capabilities() -> dict[str, Any]:
    data_dir = Path(config.DATA_DIR)
    llm_path = Path(config.LLM_MODEL_PATH)
    model_manifest = Path(getattr(config, "MODEL_RELEASE_MANIFEST_PATH", ""))
    model_errors: list[str] | None = None
    if model_manifest.is_file():
        model_errors = verify_manifest(model_manifest, llm_path.parent)

    return {
        "application": {"python": sys.version.split()[0], "frozen": bool(getattr(sys, "frozen", False))},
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
            "enabled": bool(getattr(config, "LOCAL_DESKTOP_MODE", False) and not getattr(config, "WEB_SAFE_MODE", True)),
            "launch_allowlist_configured": bool(getattr(config, "APP_LAUNCH_ALLOWLIST", ())),
            "close_allowlist_configured": bool(getattr(config, "APP_CLOSE_ALLOWLIST", ())),
        },
        "privacy": {"audit_content_logging": bool(getattr(config, "AUDIT_LOG_COMMAND_TEXT", False))},
        "perception": {
            "enabled": bool(getattr(config, "PERCEPTION_ENABLED", False)),
            "ocr_module": importlib.util.find_spec("pytesseract") is not None,
            "accessibility_module": importlib.util.find_spec("uiautomation") is not None,
        },
        "frontend": {"built": Path(getattr(config, "FRONTEND_DIST_DIR", "")).is_dir()},
    }


def strict_failures(report: dict[str, Any]) -> list[str]:
    failures = []
    if not report["runtime_state"]["directory_writable"]:
        failures.append("runtime_state_not_writable")
    if report["privacy"]["audit_content_logging"]:
        failures.append("audit_content_logging_enabled")
    errors = report["local_models"]["release_manifest_errors"]
    if errors:
        failures.extend(errors)
    return failures
