import json
import logging
import os
import threading
import time
from logging.handlers import RotatingFileHandler
from typing import Optional

import config

logger = logging.getLogger(__name__)


def _resolve_audit_log_path() -> str:
    configured = getattr(config, "AUDIT_LOG_PATH", None)
    if configured:
        return os.path.abspath(configured)
    data_dir = getattr(config, "DATA_DIR", None)
    if data_dir:
        return os.path.abspath(os.path.join(data_dir, "audit.jsonl"))
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "audit.jsonl"))


_DEFAULT_AUDIT_LOG_PATH = _resolve_audit_log_path()
AUDIT_LOG_PATH = _DEFAULT_AUDIT_LOG_PATH

_handler_lock = threading.Lock()
_cached_handler = None
_cached_handler_path = None


def _get_rotating_handler(path: str) -> RotatingFileHandler:
    global _cached_handler, _cached_handler_path
    with _handler_lock:
        if _cached_handler is not None and _cached_handler_path == path:
            return _cached_handler
        if _cached_handler is not None:
            try:
                _cached_handler.close()
            except Exception:
                pass
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handler = RotatingFileHandler(
            path,
            maxBytes=10 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        _cached_handler = handler
        _cached_handler_path = path
        return _cached_handler


def log_audit_event(
    command: str,
    action_status: str,
    response: str,
    engine: str,
    sentiment: str,
    confidence: float = None,
    intent: str = None,
    latency_ms: float = 0.0,
    confirmation_phrase: Optional[str] = None,
    *,
    risk_tier: Optional[str] = None,
    policy_decision: Optional[str] = None,
    model_id: Optional[str] = None,
    tool_calls_attempted: Optional[list[str]] = None,
    guardrail_flags: Optional[list[str]] = None,
    command_id: Optional[str] = None,
):
    if not getattr(config, "AUDIT_LOG_ENABLED", True):
        return
    try:
        current_path = (
            _resolve_audit_log_path()
            if AUDIT_LOG_PATH == _DEFAULT_AUDIT_LOG_PATH
            else AUDIT_LOG_PATH
        )
        os.makedirs(os.path.dirname(current_path), exist_ok=True)
        event = {
            "timestamp": time.time(),
            "action_status": action_status,
            "engine": engine,
            "sentiment": sentiment,
            "confidence": confidence,
            "intent": intent,
            "latency_ms": latency_ms,
        }
        if risk_tier:
            event["risk_tier"] = risk_tier
        if policy_decision:
            event["policy_decision"] = policy_decision
        if model_id:
            event["model_id"] = model_id
        if tool_calls_attempted:
            event["tool_calls_attempted"] = list(tool_calls_attempted)
        if guardrail_flags:
            event["guardrail_flags"] = list(guardrail_flags)
        if command_id:
            event["command_id"] = command_id
        if getattr(config, "AUDIT_LOG_COMMAND_TEXT", False):
            event["command"] = command
            event["response"] = response
            if confirmation_phrase:
                event["confirmation_phrase"] = confirmation_phrase

        handler = _get_rotating_handler(current_path)
        record = logging.LogRecord(
            name="meero.audit",
            level=logging.INFO,
            pathname=__file__,
            lineno=0,
            msg=json.dumps(event),
            args=(),
            exc_info=None,
        )
        handler.handle(record)
        with _handler_lock:
            handler.flush()
    except Exception:
        logger.error("Failed to write audit log")


def summarize_audit_log(path: Optional[str] = None, max_events: int = 5000) -> dict:
    """Aggregate privacy-safe governance metrics from audit.jsonl without returning command text."""
    target = path or (
        _resolve_audit_log_path() if AUDIT_LOG_PATH == _DEFAULT_AUDIT_LOG_PATH else AUDIT_LOG_PATH
    )
    summary: dict = {
        "total_events": 0,
        "by_status": {},
        "by_engine": {},
        "by_risk_tier": {},
        "by_policy_decision": {},
        "guardrail_triggers": {},
    }
    if not target or not os.path.exists(target):
        return summary

    lines: list[str] = []
    try:
        with open(target, "r", encoding="utf-8") as handle:
            lines = handle.readlines()[-max_events:]
    except Exception:
        logger.warning("Could not read audit log summary")
        return summary

    for raw_line in lines:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            event = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        summary["total_events"] += 1
        for key, bucket in (
            ("action_status", "by_status"),
            ("engine", "by_engine"),
            ("risk_tier", "by_risk_tier"),
            ("policy_decision", "by_policy_decision"),
        ):
            val = event.get(key)
            if val:
                summary[bucket][str(val)] = summary[bucket].get(str(val), 0) + 1
        for flag in event.get("guardrail_flags") or ():
            summary["guardrail_triggers"][str(flag)] = (
                summary["guardrail_triggers"].get(str(flag), 0) + 1
            )
    return summary
