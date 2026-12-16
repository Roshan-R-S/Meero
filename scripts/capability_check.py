#!/usr/bin/env python3
"""Report whether a Meero installation has the requested local capabilities."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.capability_check import collect_capabilities, strict_failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict", action="store_true", help="Fail if baseline release checks do not pass"
    )
    parser.add_argument("--json", action="store_true", help="Emit only JSON")
    parser.add_argument(
        "--profile",
        choices=("development", "web_safe", "desktop", "voice", "network"),
        default=None,
    )
    args = parser.parse_args()
    report = collect_capabilities(args.profile)
    failures = strict_failures(report, profile=args.profile)
    payload = {
        "profile": report["profile"],
        "capabilities": report,
        "errors": failures,
        "warnings": report["warnings"],
        "strict_failures": failures,
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"profile: {payload['profile']}")
        print(f"errors: {payload['errors']}")
        print(f"warnings: {payload['warnings']}")
        print(f"desktop_enabled: {report['desktop']['enabled']}")
        print(f"frontend_built: {report['frontend']['built']}")
    return 1 if args.strict and failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
