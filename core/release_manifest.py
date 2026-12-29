"""Build and verify checksummed, local release manifests."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(
    paths: Iterable[str | Path],
    *,
    application_version: str,
    model_cards: dict[str, dict] | None = None,
) -> dict:
    artifacts = []
    cards = model_cards or {}
    for candidate in paths:
        path = Path(candidate).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Artifact does not exist: {path}")
        entry: dict = {
            "name": path.name,
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
        if path.name in cards and isinstance(cards[path.name], dict):
            entry["model_card"] = dict(cards[path.name])
        artifacts.append(entry)
    return {
        "schema_version": 1,
        "application_version": application_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifacts": artifacts,
    }


def read_manifest(manifest_path: str | Path) -> dict | None:
    path = Path(manifest_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_manifest(manifest: dict, output_path: str | Path) -> Path:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output


def verify_manifest(
    manifest_path: str | Path, artifact_dir: str | Path, *, required=()
) -> list[str]:
    """Return mismatches rather than raising, suitable for capability checks."""
    manifest = read_manifest(manifest_path)
    if not manifest or manifest.get("schema_version") != 1:
        return ["invalid_manifest_schema"]
    entries = manifest.get("artifacts")
    if not isinstance(entries, list) or not entries:
        return ["missing_manifest_artifacts"]
    errors = []
    root = Path(artifact_dir).resolve()
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            return ["invalid_manifest_artifact"]
        name = entry.get("name")
        digest = entry.get("sha256")
        size = entry.get("bytes")
        if (
            not isinstance(name, str)
            or not name
            or name in {".", ".."}
            or any(c in name for c in "/\\:\x00")
            or name.casefold() in seen
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
            or type(size) is not int
            or size < 0
        ):
            return ["invalid_manifest_artifact"]
        seen.add(name.casefold())
        path = root / name
        if path.is_symlink() or path.resolve().parent != root or not path.is_file():
            errors.append(f"missing:{name}")
        elif path.stat().st_size != size or sha256_file(path) != digest:
            errors.append(f"checksum_mismatch:{name}")
    for path in required:
        path = Path(path)
        if path.name.casefold() not in seen or path.resolve().parent != root:
            errors.append(f"unverified:{path.name}")
    return errors
