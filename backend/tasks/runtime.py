"""Bounded plan/execute/observe loop for verified local tool workflows."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Iterable

import config
from core.action_capabilities import RetryPolicy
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
                result=ActionResult(
                    ActionStatus.SUCCEEDED,
                    "That task is already complete.",
                    detail="already_completed",
                ),
                observations=(),
            )

        started = time.monotonic()
        budget = float(getattr(config, "TASK_MAX_RUNTIME_SECONDS", 30.0))
        lease_seconds = float(getattr(config, "TASK_STEP_LEASE_SECONDS", 30.0))
        observations: list[dict[str, Any]] = []
        for step in task.steps:
            if step.status == ActionStatus.SUCCEEDED.value:
                continue

            if step.status == "executing":
                stale_before = time.time() - lease_seconds
                if not self.store.mark_stale_execution_uncertain(
                    task_id, step.position, stale_before=stale_before
                ):
                    result = ActionResult(
                        ActionStatus.CLARIFY,
                        "That task step is already being executed.",
                        detail="step_already_executing",
                    )
                    return TaskExecution(
                        self.store.get(task_id, session_id=session_id),
                        result,
                        tuple(observations),
                    )
                step = self.store.get(task_id, session_id=session_id).steps[step.position]

            if step.status == "uncertain":
                safe_retry = step.retry_policy in {
                    RetryPolicy.RETRY_ONCE.value,
                    RetryPolicy.IDEMPOTENCY_KEY.value,
                }
                if safe_retry and step.attempt_count < 2:
                    self.store.retry_uncertain_step(task_id, step.position)
                    step = self.store.get(task_id, session_id=session_id).steps[step.position]
                else:
                    self.store.set_task_status(task_id, "review_required")
                    result = ActionResult(
                        ActionStatus.CLARIFY,
                        "This task has an uncertain side effect and needs explicit review.",
                        detail="review_required",
                    )
                    return TaskExecution(
                        self.store.get(task_id, session_id=session_id),
                        result,
                        tuple(observations),
                    )

            if step.status != "pending":
                result = ActionResult(
                    ActionStatus.FAILED,
                    "A prerequisite task step did not complete, so I stopped the workflow.",
                    detail="blocked_prerequisite",
                )
                self.store.set_task_status(task_id, "blocked")
                return TaskExecution(
                    self.store.get(task_id, session_id=session_id), result, tuple(observations)
                )
            if cancellation_token and cancellation_token.is_cancelled():
                result = ActionResult(
                    ActionStatus.CANCELLED, "Task cancelled.", detail="user_cancelled"
                )
                self.store.complete_step(
                    task_id,
                    step.position,
                    status=result.status.value,
                    result={"status": result.status.value, "detail": result.detail},
                )
                self._stop(task_id, step.position, result)
                return TaskExecution(
                    self.store.get(task_id, session_id=session_id), result, tuple(observations)
                )
            if time.monotonic() - started > budget:
                result = ActionResult(
                    ActionStatus.TIMED_OUT,
                    "The task time budget was reached.",
                    detail="task_budget_exhausted",
                )
                self.store.complete_step(
                    task_id,
                    step.position,
                    status=result.status.value,
                    result={"status": result.status.value, "detail": result.detail},
                )
                self._stop(task_id, step.position, result)
                return TaskExecution(
                    self.store.get(task_id, session_id=session_id), result, tuple(observations)
                )

            execution_id = self.store.claim_step(task_id, step.position)
            if execution_id is None:
                result = ActionResult(
                    ActionStatus.CLARIFY,
                    "That task step was claimed by another worker.",
                    detail="step_claim_conflict",
                )
                return TaskExecution(
                    self.store.get(task_id, session_id=session_id),
                    result,
                    tuple(observations),
                )

            result = execute_tool(
                step.tool_name,
                step.args,
                actions,
                client_is_local=client_is_local,
                model_generated=True,
                execution_id=execution_id,
            )
            observation = {
                "tool": step.tool_name,
                "status": result.status.value,
                "detail": result.detail,
            }
            observations.append(observation)
            self.store.complete_step(
                task_id,
                step.position,
                status=result.status.value,
                result={
                    "status": result.status.value,
                    "detail": result.detail,
                    "metadata": result.metadata,
                },
                execution_id=execution_id,
            )
            if result.status != ActionStatus.SUCCEEDED:
                self._stop(task_id, step.position, result)
                return TaskExecution(
                    self.store.get(task_id, session_id=session_id), result, tuple(observations)
                )

        self.store.set_task_status(task_id, "completed")
        completed = ActionResult(
            ActionStatus.SUCCEEDED, "The task completed successfully.", detail="task_completed"
        )
        return TaskExecution(
            self.store.get(task_id, session_id=session_id), completed, tuple(observations)
        )

    def review(
        self,
        task_id: str,
        *,
        session_id: str,
        position: int,
        decision: str,
    ) -> TaskRecord:
        task = self.store.get(task_id, session_id=session_id)
        if task is None:
            raise KeyError("task_not_found")
        if not 0 <= position < len(task.steps):
            raise ValueError("task_step_not_found")
        if not self.store.review_step(task_id, position, decision):
            raise ValueError("task_step_is_not_uncertain")
        return self.store.get(task_id, session_id=session_id)

    def _stop(self, task_id: str, position: int, result: ActionResult) -> None:
        final_status = "cancelled" if result.status == ActionStatus.CANCELLED else "blocked"
        self.store.block_remaining(task_id, position)
        self.store.set_task_status(task_id, final_status)
