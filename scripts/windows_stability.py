"""Repeat cancellation and WebKit history checks under normal and bounded CPU load."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    env = dict(os.environ, MEERO_EXTENDED_BROWSERS="1")
    for key in ("PYTHONHOME", "UV_INTERNAL__PYTHONHOME"):
        env.pop(key, None)
    failures = []
    for mode in ("normal", "busy"):
        load = None
        try:
            if mode == "busy":
                load = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        "import time; end=time.monotonic()+900\nwhile time.monotonic()<end: pass",
                    ],
                    env=env,
                )
            print(mode, flush=True)
            for i in range(10):
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pytest",
                        "-o",
                        "addopts=",
                        "-q",
                        "tests/test_voice_worker.py",
                    ],
                    cwd=ROOT,
                    env=env,
                    timeout=60,
                )
                if result.returncode:
                    failures.append((mode, "worker", i))
            result = subprocess.run(
                [
                    shutil.which("pnpm.cmd") or "pnpm",
                    "exec",
                    "playwright",
                    "test",
                    "app.spec.js",
                    "-g",
                    "typed command flow records history",
                    "--project=webkit",
                    "--repeat-each=10",
                    "--workers=1",
                    "--reporter=list",
                ],
                cwd=ROOT / "frontend",
                env=env,
                timeout=700,
            )
            if result.returncode:
                failures.append((mode, "webkit"))
            if load and load.poll() is not None:
                failures.append((mode, "load-ended"))
        finally:
            if load and load.poll() is None:
                load.terminate()
                load.wait(timeout=10)
    print("Failures", failures)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
