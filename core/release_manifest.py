"""Build and verify checksummed, local release manifests."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Iterable


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(paths: Iterable[str | Path], *, application_version: str) -> dict:
    artifacts = []
    for candidate in paths:
        path = Path(candidate).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Artifact does not exist: {path}")
        artifacts.append(
            {
                "name": path.name,
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
        )
    return {
        "schema_version": 1,
        "application_version": application_version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifacts": artifacts,
    }


def write_manifest(manifest: dict, output_path: str | Path) -> Path:
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return output


def verify_manifest(manifest_path: str | Path, artifact_dir: str | Path) -> list[str]:
    """Return mismatches rather than raising, suitable for capability checks."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    errors: list[str] = []
    root = Path(artifact_dir).resolve()
    for artifact in manifest.get("artifacts", []):
        name = artifact.get("name")
        expected = artifact.get("sha256")
        if not isinstance(name, str) or Path(name).name != name or not isinstance(expected, str):
            errors.append("invalid_manifest_artifact")
            continue
        path = root / name
        if not path.is_file():
            errors.append(f"missing:{name}")
        elif sha256_file(path) != expected:
            errors.append(f"checksum_mismatch:{name}")
    return errors
