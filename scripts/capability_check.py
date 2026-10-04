#!/usr/bin/env python3
"""Report whether a Meero installation has the requested local capabilities."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.capability_check import collect_capabilities, strict_failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Fail if baseline release checks do not pass")
    parser.add_argument("--json", action="store_true", help="Emit only JSON")
    args = parser.parse_args()
    report = collect_capabilities()
    failures = strict_failures(report)
    payload = {"capabilities": report, "strict_failures": failures}
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 1 if args.strict and failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
