import threading
import time

from backend.voice.worker_pool import SupervisedVoiceWorker
from core.action_result import ActionCancelled, CancellationToken


def test_blocked_worker_is_replaced_after_cancellation():
    worker = SupervisedVoiceWorker("test", "test")
    cancellation = CancellationToken()
    result = {}

    def run_blocked_job():
        try:
            worker.call(
                "sleep",
                "5",
                command_id="voice-command",
                session_id="voice-session",
                timeout=10,
                cancellation_token=cancellation,
            )
        except Exception as exc:  # noqa: BLE001 - assertion captures worker outcome
            result["error"] = exc

    thread = threading.Thread(target=run_blocked_job)
    started = time.monotonic()
    submitted = threading.Event()
    original_check = cancellation.is_cancelled

    def observe_submission():
        submitted.set()
        return original_check()

    cancellation.is_cancelled = observe_submission
    thread.start()
    assert submitted.wait(2)
    cancellation.cancel()
    thread.join(timeout=1)

    assert not thread.is_alive()
    assert time.monotonic() - started < 1
    assert isinstance(result.get("error"), ActionCancelled)
    assert worker.call("echo", "next", timeout=2) == "next"
    worker.close()
