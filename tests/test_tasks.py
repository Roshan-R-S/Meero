from backend.tasks.runtime import TaskRuntime
from backend.tasks.store import TaskStore
from core.action_result import ActionResult, ActionStatus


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
