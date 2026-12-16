#!/usr/bin/env python3
"""Small secret scanner for CI and pre-commit."""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_EXCLUDES = {
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".pytest_cache",
}

TOKEN_PATTERNS = [
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("openai_api_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
]

SENSITIVE_NAME_RE = re.compile(r"(?i)(?:api[_-]?key|secret|token|password)$")
TEXT_ASSIGNMENT_RE = re.compile(
    r"(?i)^\s*[\"']?(?P<name>[A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|password))"
    r"[\"']?\s*[:=]\s*[\"']?(?P<value>[^\s#,'\"}]+)"
)
PLACEHOLDER_MARKERS = {
    "change-this",
    "example",
    "placeholder",
    "your_",
    "your-",
    "dummy",
    "test",
    "opaque",
    "approval",
    "not-a-real",
}


def git_files() -> list[Path]:
    output = subprocess.check_output(["git", "ls-files"], text=True)
    return [Path(line) for line in output.splitlines() if line.strip()]


def walk_files(root: Path) -> list[Path]:
    files = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in DEFAULT_EXCLUDES for part in path.parts):
            continue
        files.append(path)
    return files


def is_binary(path: Path) -> bool:
    try:
        chunk = path.read_bytes()[:2048]
    except OSError:
        return True
    return b"\0" in chunk


def _looks_like_literal_secret(value: str) -> bool:
    normalized = value.strip().strip("'\"")
    lowered = normalized.lower()
    if len(normalized) < 20 or any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return False
    if normalized.startswith(("${", "$", "os.", "process.", "secrets.")):
        return False
    groups = sum(
        bool(pattern.search(normalized))
        for pattern in (
            re.compile(r"[a-z]"),
            re.compile(r"[A-Z]"),
            re.compile(r"\d"),
            re.compile(r"[_./+=-]"),
        )
    )
    return groups >= 3


def _python_literal_findings(path: Path, text: str) -> list[tuple[str, int, str]]:
    if path.suffix.lower() != ".py":
        return []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return []

    findings: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        name: str | None = None
        value_node: ast.AST | None = None
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            target = targets[0] if targets else None
            if isinstance(target, ast.Name):
                name = target.id
            value_node = node.value
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and SENSITIVE_NAME_RE.search(key.value)
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and _looks_like_literal_secret(value.value)
                ):
                    findings.append(
                        ("literal_secret_assignment", value.lineno, f"{key.value}=<redacted>")
                    )
            continue
        if (
            name
            and SENSITIVE_NAME_RE.search(name)
            and isinstance(value_node, ast.Constant)
            and isinstance(value_node.value, str)
            and _looks_like_literal_secret(value_node.value)
        ):
            findings.append(("literal_secret_assignment", node.lineno, f"{name}=<redacted>"))
    return findings


def scan_file(path: Path) -> list[tuple[str, int, str]]:
    if is_binary(path):
        return []
    findings = []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        if "pragma: allowlist secret" in line:
            continue
        for name, pattern in TOKEN_PATTERNS:
            if pattern.search(line):
                findings.append((name, number, line.strip()[:160]))
        if path.suffix.lower() != ".py":
            match = TEXT_ASSIGNMENT_RE.search(line)
            if match and _looks_like_literal_secret(match.group("value")):
                findings.append(
                    ("literal_secret_assignment", number, f"{match.group('name')}=<redacted>")
                )
    findings.extend(_python_literal_findings(path, text))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument(
        "--all-files", action="store_true", help="Scan all files under the current directory"
    )
    args = parser.parse_args(argv)

    if args.paths:
        paths = args.paths
    elif args.all_files:
        paths = walk_files(Path("."))
    else:
        paths = git_files()

    failures = []
    for path in paths:
        if not path.exists() or path.is_dir():
            continue
        if any(part in DEFAULT_EXCLUDES for part in path.parts):
            continue
        for name, line_no, preview in scan_file(path):
            failures.append(f"{path}:{line_no}: {name}: {preview}")

    if failures:
        print("Potential secrets found:", file=sys.stderr)
        for failure in failures:
            print(failure, file=sys.stderr)
        print("Add 'pragma: allowlist secret' only for intentional test fixtures.", file=sys.stderr)
        return 1

    print("No obvious secrets found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
