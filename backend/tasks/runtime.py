"""Bounded plan/execute/observe loop for verified local tool workflows."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Iterable

import config
from core.action_result import ActionResult, ActionStatus, CancellationToken
from core.tool_registry import execute_tool

from .store import TaskRecord, TaskStore


@dataclass(frozen=True)
class TaskExecution:
    task: TaskRecord
    result: ActionResult
    observations: tuple[dict[str, Any], ...]


class TaskRuntime:
    """Execute an approved bounded plan without replaying completed effects."""

    def __init__(self, store: TaskStore | None = None):
        self.store = store or TaskStore()

    def start(
        self,
        steps: Iterable[dict[str, Any]],
        *,
        session_id: str,
        command_id: str | None,
        actions: Any,
        client_is_local: bool,
        cancellation_token: CancellationToken | None = None,
    ) -> TaskExecution:
        task = self.store.create(steps, session_id=session_id, command_id=command_id)
        return self.resume(
            task.task_id,
            session_id=session_id,
            actions=actions,
            client_is_local=client_is_local,
            cancellation_token=cancellation_token,
        )

    def resume(
        self,
        task_id: str,
        *,
        session_id: str,
        actions: Any,
        client_is_local: bool,
        cancellation_token: CancellationToken | None = None,
    ) -> TaskExecution:
        task = self.store.get(task_id, session_id=session_id)
        if task is None:
            raise KeyError("task_not_found")
        if task.status == "completed":
            return TaskExecution(
                task=task,
                result=ActionResult(ActionStatus.SUCCEEDED, "That task is already complete.", detail="already_completed"),
                observations=(),
            )

        started = time.monotonic()
        budget = float(getattr(config, "TASK_MAX_RUNTIME_SECONDS", 30.0))
        self.store.set_task_status(task_id, "running")
        observations: list[dict[str, Any]] = []
        for step in task.steps:
            if step.status == ActionStatus.SUCCEEDED.value:
                continue
            if step.status not in {"pending", "running"}:
                result = ActionResult(
                    ActionStatus.FAILED,
                    "A prerequisite task step did not complete, so I stopped the workflow.",
                    detail="blocked_prerequisite",
                )
                self.store.set_task_status(task_id, "blocked")
                return TaskExecution(self.store.get(task_id, session_id=session_id), result, tuple(observations))
            if cancellation_token and cancellation_token.is_cancelled():
                result = ActionResult(ActionStatus.CANCELLED, "Task cancelled.", detail="user_cancelled")
                self._stop(task_id, step.position, result)
                return TaskExecution(self.store.get(task_id, session_id=session_id), result, tuple(observations))
            if time.monotonic() - started > budget:
                result = ActionResult(ActionStatus.TIMED_OUT, "The task time budget was reached.", detail="task_budget_exhausted")
                self._stop(task_id, step.position, result)
                return TaskExecution(self.store.get(task_id, session_id=session_id), result, tuple(observations))

            result = execute_tool(
                step.tool_name,
                step.args,
                actions,
                client_is_local=client_is_local,
                model_generated=True,
            )
            observation = {"tool": step.tool_name, "status": result.status.value, "detail": result.detail}
            observations.append(observation)
            self.store.complete_step(
                task_id,
                step.position,
                status=result.status.value,
                result={"status": result.status.value, "detail": result.detail, "metadata": result.metadata},
            )
            if result.status != ActionStatus.SUCCEEDED:
                self._stop(task_id, step.position, result)
                return TaskExecution(self.store.get(task_id, session_id=session_id), result, tuple(observations))

        self.store.set_task_status(task_id, "completed")
        completed = ActionResult(ActionStatus.SUCCEEDED, "The task completed successfully.", detail="task_completed")
        return TaskExecution(self.store.get(task_id, session_id=session_id), completed, tuple(observations))

    def _stop(self, task_id: str, position: int, result: ActionResult) -> None:
        final_status = "cancelled" if result.status == ActionStatus.CANCELLED else "blocked"
        self.store.block_remaining(task_id, position)
        self.store.set_task_status(task_id, final_status)
