import sqlite3
import threading

import pytest

from backend.tasks.runtime import TaskRuntime
from backend.tasks.store import TaskStore
from core.action_result import ActionResult, ActionStatus
from core.reminder_service import ReminderService


def test_task_runtime_persists_steps_and_never_replays_completed_work(tmp_path, monkeypatch):
    store = TaskStore(str(tmp_path / "tasks.db"))
    calls = []

    def fake_execute(tool_name, _args, _actions, **_kwargs):
        calls.append(tool_name)
        return ActionResult(ActionStatus.SUCCEEDED, f"completed {tool_name}")

    monkeypatch.setattr("backend.tasks.runtime.execute_tool", fake_execute)
    runtime = TaskRuntime(store)
    execution = runtime.start(
        [{"tool": "tell_time", "args": {"query_type": "time"}}, {"tool": "tell_joke", "args": {}}],
        session_id="session-a",
        command_id="command-123",
        actions=object(),
        client_is_local=True,
    )

    assert execution.task.status == "completed"
    assert [step.status for step in execution.task.steps] == ["succeeded", "succeeded"]
    assert calls == ["tell_time", "tell_joke"]

    resumed = TaskRuntime(TaskStore(str(tmp_path / "tasks.db"))).resume(
        execution.task.task_id,
        session_id="session-a",
        actions=object(),
        client_is_local=True,
    )
    assert resumed.result.detail == "already_completed"
    assert calls == ["tell_time", "tell_joke"]


def test_task_runtime_stops_remaining_steps_after_failed_prerequisite(tmp_path, monkeypatch):
    store = TaskStore(str(tmp_path / "tasks.db"))
    calls = []

    def fake_execute(tool_name, _args, _actions, **_kwargs):
        calls.append(tool_name)
        if tool_name == "tell_joke":
            return ActionResult(ActionStatus.FAILED, "second step failed", detail="test_failure")
        return ActionResult(ActionStatus.SUCCEEDED, "first step completed")

    monkeypatch.setattr("backend.tasks.runtime.execute_tool", fake_execute)
    execution = TaskRuntime(store).start(
        [
            {"tool": "tell_time", "args": {"query_type": "time"}},
            {"tool": "tell_joke", "args": {}},
            {"tool": "system_condition", "args": {}},
        ],
        session_id="session-a",
        command_id="command-456",
        actions=object(),
        client_is_local=True,
    )

    assert execution.result.status == ActionStatus.FAILED
    assert execution.task.status == "blocked"
    assert [step.status for step in execution.task.steps] == ["succeeded", "failed", "blocked"]
    assert calls == ["tell_time", "tell_joke"]


def test_task_runtime_resume_after_restart_skips_previously_recorded_step(tmp_path, monkeypatch):
    path = str(tmp_path / "tasks.db")
    store = TaskStore(path)
    task = store.create(
        [{"tool": "tell_time", "args": {"query_type": "time"}}, {"tool": "tell_joke", "args": {}}],
        session_id="session-a",
        command_id="command-789",
    )
    store.complete_step(
        task.task_id,
        0,
        status=ActionStatus.SUCCEEDED.value,
        result={"status": "succeeded", "detail": "completed before restart", "metadata": {}},
    )
    store.set_task_status(task.task_id, "running")
    calls = []

    def fake_execute(tool_name, _args, _actions, **_kwargs):
        calls.append(tool_name)
        return ActionResult(ActionStatus.SUCCEEDED, "completed after restart")

    monkeypatch.setattr("backend.tasks.runtime.execute_tool", fake_execute)
    execution = TaskRuntime(TaskStore(path)).resume(
        task.task_id,
        session_id="session-a",
        actions=object(),
        client_is_local=True,
    )

    assert execution.task.status == "completed"
    assert calls == ["tell_joke"]


def test_crash_after_claim_retries_safe_step_once(tmp_path, monkeypatch):
    path = str(tmp_path / "tasks.db")
    store = TaskStore(path)
    task = store.create(
        [{"tool": "tell_time", "args": {"query_type": "time"}}],
        session_id="session-a",
    )

    monkeypatch.setattr(
        "backend.tasks.runtime.execute_tool",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected crash")),
    )
    with pytest.raises(RuntimeError, match="injected crash"):
        TaskRuntime(store).resume(
            task.task_id,
            session_id="session-a",
            actions=object(),
            client_is_local=True,
        )
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE task_steps SET started_at = 0 WHERE task_id = ?", (task.task_id,))

    calls = []

    def succeed(*_args, **_kwargs):
        calls.append("called")
        return ActionResult(ActionStatus.SUCCEEDED, "done")

    monkeypatch.setattr("backend.tasks.runtime.execute_tool", succeed)
    result = TaskRuntime(TaskStore(path)).resume(
        task.task_id,
        session_id="session-a",
        actions=object(),
        client_is_local=True,
    )
    assert result.task.status == "completed"
    assert result.task.steps[0].attempt_count == 2
    assert calls == ["called"]


def test_crash_after_claim_requires_review_for_non_idempotent_step(tmp_path, monkeypatch):
    path = str(tmp_path / "tasks.db")
    store = TaskStore(path)
    task = store.create(
        [{"tool": "open_app", "args": {"name": "notepad"}}],
        session_id="session-a",
    )
    monkeypatch.setattr(
        "backend.tasks.runtime.execute_tool",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected crash")),
    )
    with pytest.raises(RuntimeError):
        TaskRuntime(store).resume(
            task.task_id,
            session_id="session-a",
            actions=object(),
            client_is_local=True,
        )
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE task_steps SET started_at = 0 WHERE task_id = ?", (task.task_id,))

    result = TaskRuntime(TaskStore(path)).resume(
        task.task_id,
        session_id="session-a",
        actions=object(),
        client_is_local=True,
    )
    assert result.result.detail == "review_required"
    assert result.task.status == "review_required"
    assert result.task.steps[0].status == "uncertain"


def test_concurrent_resume_claims_step_at_most_once(tmp_path, monkeypatch):
    store = TaskStore(str(tmp_path / "tasks.db"))
    task = store.create(
        [{"tool": "tell_time", "args": {"query_type": "time"}}],
        session_id="session-a",
    )
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def execute(*_args, **_kwargs):
        calls.append("called")
        entered.set()
        release.wait(timeout=2)
        return ActionResult(ActionStatus.SUCCEEDED, "done")

    monkeypatch.setattr("backend.tasks.runtime.execute_tool", execute)
    results = []

    def resume():
        results.append(
            TaskRuntime(TaskStore(store.db_path)).resume(
                task.task_id,
                session_id="session-a",
                actions=object(),
                client_is_local=True,
            )
        )

    first = threading.Thread(target=resume)
    second = threading.Thread(target=resume)
    first.start()
    assert entered.wait(timeout=2)
    second.start()
    second.join(timeout=2)
    release.set()
    first.join(timeout=2)

    assert calls == ["called"]
    details = {result.result.detail for result in results}
    assert "task_completed" in details
    assert details & {"step_claim_conflict", "step_already_executing"}


def test_reminder_execution_id_is_idempotent(tmp_path):
    service = ReminderService(tmp_path / "reminders.db")

    first = service.schedule("stand up", 60, idempotency_key="execution-123")
    retried = service.schedule("stand up", 60, idempotency_key="execution-123")

    assert retried.id == first.id
    assert len(service.list_pending()) == 1
