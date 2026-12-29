"""Windows desktop entry point for both source and PyInstaller."""

import multiprocessing
import os
import sys
import time
import webbrowser
from pathlib import Path


def run():
    import threading

    import uvicorn

    os.environ.setdefault("SERVE_FRONTEND", "true")
    import config
    from backend.config_validation import validate_runtime_config

    validate_runtime_config(config)
    if not config.SERVE_FRONTEND or not (Path(config.FRONTEND_DIST_DIR) / "index.html").is_file():
        raise RuntimeError(
            "Missing desktop UI. Enable SERVE_FRONTEND and run pnpm run build in frontend."
        )
    from backend.app import app

    port = int(os.environ.get("MEERO_DESKTOP_PORT", "8000"))
    if not 1 <= port <= 65535:
        raise ValueError("Invalid MEERO_DESKTOP_PORT")
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_config=None if getattr(sys, "frozen", False) else uvicorn.config.LOGGING_CONFIG,
        )
    )
    done = threading.Event()

    def open_when_ready():
        from http.client import HTTPConnection

        deadline = time.monotonic() + 90
        while not done.wait(0.2):
            if time.monotonic() > deadline:
                server.should_exit = True
                return
            if not server.started:
                continue
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                for path in ("/health", "/ui/"):
                    conn.request("GET", path)
                    response = conn.getresponse()
                    response.read()
                    if response.status != 200:
                        break
                else:
                    webbrowser.open(f"http://127.0.0.1:{port}/ui/", new=2)
                    return
            except OSError:
                continue
            finally:
                conn.close()

    if os.environ.get("MEERO_DESKTOP_OPEN_BROWSER", "true").lower() in {"true", "1", "yes", "on"}:
        threading.Thread(target=open_when_ready, daemon=True).start()
    if os.getenv("MEERO_SUPERVISED") == "1":

        def watch_parent():
            stop_path = Path(config.DATA_DIR) / ".stop"
            while not done.wait(0.1):
                if stop_path.is_file():
                    server.should_exit = True
                    return

        threading.Thread(target=watch_parent, daemon=True).start()
    try:
        server.run()
        if not server.started:
            raise RuntimeError("Meero startup failed. Check the desktop settings and port.")
    except SystemExit as exc:
        raise RuntimeError(
            f"Cannot start Meero on port {port}. Check for an existing instance."
        ) from exc
    finally:
        done.set()


def main():
    try:
        run()
    except Exception as exc:
        if sys.stderr is None and sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, str(exc), "Meero startup error", 16)
            raise SystemExit(1) from exc
        raise


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
