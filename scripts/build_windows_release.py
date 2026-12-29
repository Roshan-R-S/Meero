#!/usr/bin/env python3
"""Build the optional Windows one-directory desktop package.

The app and its models are deliberately separate: install models into the
runtime's configured model directory and create a checksum manifest for them.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.capability_check import collect_capabilities, strict_failures
from core.release_manifest import build_manifest, write_manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "windows")
    parser.add_argument("--skip-frontend", action="store_true")
    parser.add_argument(
        "--model", action="append", default=[], help="Optional local model file to checksum"
    )
    parser.add_argument("--version", default="dev")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    report = collect_capabilities("desktop")
    failures = strict_failures(report)
    if failures:
        print("Release capability failures: " + ", ".join(failures), file=sys.stderr)
        return 1
    if args.check_only:
        print("Capability check passed; no package was built.")
        return 0
    if sys.platform != "win32":
        print("The native desktop package must be built on Windows.", file=sys.stderr)
        return 1
    if not args.skip_frontend:
        subprocess.run(["pnpm.cmd", "run", "build"], cwd=ROOT / "frontend", check=True)
    frontend_dist = ROOT / "frontend" / "dist"
    if not frontend_dist.is_dir():
        print("frontend/dist is missing; build it or pass no --skip-frontend.", file=sys.stderr)
        return 1

    manifest_path = args.output / "models-release-manifest.json"
    if args.model:
        write_manifest(build_manifest(args.model, application_version=args.version), manifest_path)

    separator = ";"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--console",
        "--paths",
        str(ROOT),
        *(
            [
                "--collect-all",
                "llama_cpp",
                "--add-binary",
                str(Path(sys.prefix) / "Lib/site-packages/nvidia/cu13/bin/x86_64/*.dll")
                + ";nvidia/cu13/bin/x86_64",
            ]
            if (Path(sys.prefix) / "Lib/site-packages/llama_cpp").exists()
            else []
        ),
        "--collect-all",
        "vosk",
        "--collect-all",
        "gpt4all",
        "--collect-all",
        "vaderSentiment",
        "--hidden-import",
        "ai.llm_engine",
        "--hidden-import",
        "backend.voice.worker_pool",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.asyncio",
        "--hidden-import",
        "uvicorn.protocols.http.h11_impl",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--name",
        "Meero",
        "--distpath",
        str(args.output / "dist"),
        "--workpath",
        str(args.output / "work"),
        "--specpath",
        str(args.output / "spec"),
        "--add-data",
        f"{frontend_dist}{separator}frontend/dist",
        "--add-data",
        f"{ROOT / 'data' / 'intents.json'}{separator}data",
        str(ROOT / "backend" / "desktop_main.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    release = args.output / "dist" / "Meero"
    # GPT4All probes libllmodel.dll before its MSVC name. Frozen ctypes
    # raises PyInstallerImportError instead of FileNotFoundError for that probe.
    import shutil

    dll = release / "_internal/gpt4all/llmodel_DO_NOT_MODIFY/build/llmodel.dll"
    if dll.is_file():
        shutil.copy2(dll, dll.with_name("libllmodel.dll"))
    print(release)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
