"""Bounded offline workloads in a disposable data directory, without GUI actions."""

import concurrent.futures
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ.update(
            MEERO_DATA_DIR=tmp,
            USE_NEURAL_NET="false",
            USE_LLM="false",
            VOICE_TTS_PROVIDER="sapi",
            LOCAL_DESKTOP_MODE="false",
            WEB_SAFE_MODE="true",
        )
        from backend.app import SettingsPayload, get_settings, update_settings
        from backend.orchestrator.ai_orchestrator import AIOrchestrator
        from core.fact_store import FactStore

        store = FactStore(str(Path(tmp) / "load.db"))

        def query(i):
            start = time.perf_counter()
            result = AIOrchestrator().execute("what time is it", client_is_local=True)
            if result.action_status != "succeeded" or "time is" not in result.response.lower():
                raise RuntimeError("Time routing failed")
            return (time.perf_counter() - start) * 1000

        def memory(i):
            session = f"test-{i}"
            store.upsert(session_id=session, key="editor", value=str(i))
            if store.get(session_id=session, key="editor").value != str(i):
                raise RuntimeError("Session mismatch")

        report = {}
        for n in (1, 4, 8, 16):
            with concurrent.futures.ThreadPoolExecutor(n) as pool:
                times = list(pool.map(query, range(250)))
                list(pool.map(memory, range(125)))
                report[n] = statistics.quantiles(times, n=100)[94]
        for i in range(500):
            state = bool(i % 2)
            update_settings(SettingsPayload(show_history=state))
            if get_settings()["show_history"] != state:
                raise RuntimeError("Settings did not persist")
        print(
            json.dumps(
                dict(commands=1000, fact_roundtrips=500, settings_roundtrips=500, p95_ms=report)
            )
        )
        return int(max(report.values()) > 500)


if __name__ == "__main__":
    raise SystemExit(main())
