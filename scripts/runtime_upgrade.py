#!/usr/bin/env python3
"""Back up or migration-copy Meero runtime state without overwriting it."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
from core.runtime_data import backup_runtime_state, migrate_runtime_state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="operation", required=True)
    backup = subcommands.add_parser("backup", help="Create a timestamped backup")
    backup.add_argument("--data-dir", default=config.DATA_DIR)
    backup.add_argument("--backup-root", required=True)
    migrate = subcommands.add_parser(
        "migrate", help="Copy missing state to a new runtime directory"
    )
    migrate.add_argument("--source", required=True)
    migrate.add_argument("--destination", required=True)
    args = parser.parse_args()
    if args.operation == "backup":
        print(backup_runtime_state(args.data_dir, args.backup_root))
    else:
        for path in migrate_runtime_state(args.source, args.destination):
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
