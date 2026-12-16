"""Windows desktop host entry point used by the optional PyInstaller build."""

from __future__ import annotations

import os
import threading
import webbrowser

import uvicorn

from backend.app import app


def main() -> None:
    host = "127.0.0.1"
    port = int(os.environ.get("MEERO_DESKTOP_PORT", "8000"))
    if os.environ.get("MEERO_DESKTOP_OPEN_BROWSER", "true").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://{host}:{port}/ui/", new=2)).start()
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
