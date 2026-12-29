#!/usr/bin/env python3
"""Fail CI when generated or private runtime artifacts are tracked by Git."""

from __future__ import annotations

import re
import subprocess
import sys

DENIED = (
    re.compile(r"(^|/)[^/]+\.db(?:-(?:journal|shm|wal))?$", re.IGNORECASE),
    re.compile(r"(^|/)(?:settings\.json|audit\.jsonl)$", re.IGNORECASE),
    re.compile(r"^build/(?:validation|candidates)/", re.IGNORECASE),
    re.compile(r"^data/(?:voice-cache|screenshots)/", re.IGNORECASE),
    re.compile(r"^frontend/(?:dist|test-results|playwright-report)/", re.IGNORECASE),
    re.compile(r"^models/.*\.(?:h5|pkl|gguf)$", re.IGNORECASE),
    re.compile(r"^models/.*(?:_eval|diagnostics|sweep).*\.json$", re.IGNORECASE),
)


def tracked_artifacts(paths: list[str]) -> list[str]:
    return sorted(path for path in paths if any(pattern.search(path) for pattern in DENIED))


def main() -> int:
    output = subprocess.check_output(["git", "ls-files"], text=True)
    failures = tracked_artifacts([line.strip().replace("\\", "/") for line in output.splitlines()])
    if failures:
        print("Generated or private runtime artifacts are tracked:", file=sys.stderr)
        for path in failures:
            print(f"- {path}", file=sys.stderr)
        return 1
    print("Tracked artifact hygiene check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
