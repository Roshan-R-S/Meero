"""Upgrade-safe management of Meero's local runtime state."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import shutil


RUNTIME_FILES = (
    "conversation.db",
    "facts.db",
    "tasks.db",
    "perception.db",
    "integration_drafts.db",
    "reminders.db",
    "settings.json",
)


def backup_runtime_state(data_dir: str | Path, backup_root: str | Path) -> Path:
    """Create a timestamped, non-destructive backup of known mutable state."""
    source = Path(data_dir).resolve()
    root = Path(backup_root).resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Runtime data directory does not exist: {source}")
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"meero-runtime-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    destination.mkdir()
    for name in RUNTIME_FILES:
        origin = source / name
        if origin.is_file():
            shutil.copy2(origin, destination / name)
    return destination


def migrate_runtime_state(source_dir: str | Path, destination_dir: str | Path) -> list[Path]:
    """Copy known state only when the destination has no corresponding file.

    The function never overwrites data and deliberately excludes captures and
    audit logs, which may need separate user review due to their sensitivity.
    """
    source = Path(source_dir).resolve()
    destination = Path(destination_dir).resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Source runtime data directory does not exist: {source}")
    destination.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in RUNTIME_FILES:
        origin = source / name
        target = destination / name
        if origin.is_file() and not target.exists():
            shutil.copy2(origin, target)
            copied.append(target)
    return copied
