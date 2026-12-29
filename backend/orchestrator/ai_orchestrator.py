from __future__ import annotations

import concurrent.futures
import logging
import os
import time
from typing import Callable, Optional

import config
from backend.schemas import CommandOutcome
from backend.telemetry import log_audit_event
from core.action_result import (
    ACTION_TIMEOUT_RESULT,
    FALLBACK_RESULT,
    ActionResult,
    ActionStatus,
    CancellationToken,
)
from core.actions import Actions
from core.response_collector import ResponseCollector

from .decision_trace import DecisionTrace
from .execution_context import ExecutionContext
from .fallback_policy import FallbackPolicy
from .outcome_builder import OutcomeBuilder
from .safety_policy import SafetyPolicy

logger = logging.getLogger(__name__)

_ACTIONS_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=int(os.environ.get("ACTIONS_WORKERS", "4")),
    thread_name_prefix="meero-actions",
)


class AIOrchestrator:
    def __init__(
        self,
        *,
        safety_policy: Optional[SafetyPolicy] = None,
        fallback_policy: Optional[FallbackPolicy] = None,
        outcome_builder: Optional[OutcomeBuilder] = None,
        response_collector_factory: Callable[[], ResponseCollector] = ResponseCollector,
        actions_factory: Callable[[ResponseCollector], Actions] = Actions,
    ):
        self.safety_policy = safety_policy or SafetyPolicy()
        self.fallback_policy = fallback_policy or FallbackPolicy()
        self.outcome_builder = outcome_builder or OutcomeBuilder()
        self.response_collector_factory = response_collector_factory
        self.actions_factory = actions_factory

    def execute(
        self,
        query: str,
        *,
        mode: str = "voice",
        confirm: bool = False,
        pending_command: Optional[str] = None,
        brain=None,
        llm=None,
        conversation_history=None,
        memory_summary_fn: Optional[Callable[[], str]] = None,
        knowledge_context_fn: Optional[Callable[[str], str]] = None,
        append_conversation_fn: Optional[Callable[[str, str], None]] = None,
        analyze_sentiment_fn: Optional[Callable[[str], str]] = None,
        client_is_local: bool = True,
        command_id: Optional[str] = None,
        session_id: str = "default",
        on_text_delta: Optional[Callable[[str], None]] = None,
        cancellation_token: CancellationToken | None = None,
    ) -> CommandOutcome:
        started = time.perf_counter()
        cancellation_token = cancellation_token or CancellationToken()
        context = ExecutionContext.build(
            query,
            mode=mode,
            confirm=confirm,
            pending_command=pending_command,
            client_is_local=client_is_local,
        )
        trace = DecisionTrace()
        metadata = {"engine": "actions"}
        if command_id:
            metadata["command_id"] = command_id
        outcome: Optional[CommandOutcome] = None
        try:
            if cancellation_token.is_cancelled():
                trace.add("voice_turn", "cancelled", reason="turn_cancelled")
                outcome = self.outcome_builder.build(
                    "Voice turn cancelled.",
                    ActionStatus.CANCELLED.value,
                    sentiment="neutral",
                    metadata={
                        "engine": "voice_turn",
                        "fallback_reason": "turn_cancelled",
                        **({"command_id": command_id} if command_id else {}),
                    },
                    trace=trace,
                )
                return outcome
            response_collector = self.response_collector_factory()
            actions = self.actions_factory(response_collector)
            route_match = actions.match_route(context.routing_text)
            risk_tier = route_match.capability.risk_tier if route_match is not None else "low"
            safety = self.safety_policy.evaluate(context, actions, route_match)
            if not safety.allowed:
                policy_decision = safety.reason or safety.action_status
                trace.add("safety", safety.action_status, reason=safety.reason)
                outcome = self.outcome_builder.build(
                    safety.response,
                    safety.action_status,
                    sentiment="negative" if safety.action_status == "denied" else "neutral",
                    pending_command=safety.pending_command,
                    suggested_action=safety.suggested_action,
                    metadata={
                        "engine": "actions",
                        "fallback_reason": safety.reason,
                        "risk_tier": risk_tier,
                        "policy_decision": policy_decision,
                        **({"command_id": command_id} if command_id else {}),
                    },
                    trace=trace,
                )
                return outcome
            policy_decision = "allowed"

            trace.add("safety", "allowed")
            actions_started = time.perf_counter()
            action_timeout = getattr(config, "ACTIONS_TIMEOUT_SECONDS", 10.0)

            try:
                future = _ACTIONS_EXECUTOR.submit(
                    actions.process_command,
                    context.routing_text,
                    input_func=(lambda: "yes") if context.confirm else (lambda: "None"),
                    exit_func=lambda: response_collector.speak("Disconnecting..."),
                    confirmation_prechecked=True,
                    cancellation_token=cancellation_token,
                    route_match=route_match,
                )
                result = future.result(timeout=action_timeout)
            except concurrent.futures.TimeoutError:
                cancellation_token.cancel()
                future.cancel()
                result = ACTION_TIMEOUT_RESULT
            actions_latency_ms = (time.perf_counter() - actions_started) * 1000

            if result == FALLBACK_RESULT:
                metadata = {"engine": "fallback", "fallback_reason": "actions_unhandled"}
                if command_id:
                    metadata["command_id"] = command_id
                trace.add(
                    "actions",
                    "unhandled",
                    reason="actions_unhandled",
                    latency_ms=actions_latency_ms,
                )
                summary = self._memory_summary(memory_summary_fn)
                knowledge_context = self._knowledge_context(knowledge_context_fn, context.raw_text)
                response_text = self.fallback_policy.run(
                    routing_text=context.routing_text,
                    raw_text=context.raw_text,
                    brain=brain,
                    llm=llm,
                    history=conversation_history,
                    memory_summary=summary,
                    knowledge_context=knowledge_context,
                    metadata=metadata,
                    trace=trace,
                    actions=actions,
                    mode=context.mode,
                    client_is_local=context.client_is_local,
                    on_text_delta=on_text_delta,
                    cancellation_token=cancellation_token,
                    session_id=session_id,
                    command_id=command_id,
                )
                if cancellation_token.is_cancelled():
                    outcome = self.outcome_builder.build(
                        "Voice turn cancelled.",
                        ActionStatus.CANCELLED.value,
                        sentiment="neutral",
                        metadata={
                            "engine": "voice_turn",
                            "fallback_reason": "turn_cancelled",
                            **({"command_id": command_id} if command_id else {}),
                        },
                        trace=trace,
                    )
                    return outcome
                action_status = metadata.pop("tool_action_status", ActionStatus.SUCCEEDED.value)
                if not response_text:
                    response_text = "I am unable to process that request."
                    action_status = ActionStatus.UNSUPPORTED.value
                    metadata.update(engine="none", fallback_reason="all_engines_failed")
                    trace.add("fallback", "failed", reason="all_engines_failed")
                response_collector.speak(response_text)
                sentiment = (
                    analyze_sentiment_fn(response_text) if analyze_sentiment_fn else "neutral"
                )
            elif isinstance(result, ActionResult):
                trace.add(
                    "actions",
                    result.status.value,
                    reason=result.detail or None,
                    latency_ms=actions_latency_ms,
                )
                if result.status != ActionStatus.SUCCEEDED:
                    outcome = self.outcome_builder.build(
                        response_collector.get_response()
                        or result.spoken
                        or "I could not complete that action.",
                        result.status.value,
                        sentiment="negative"
                        if result.status
                        in {ActionStatus.DENIED, ActionStatus.FAILED, ActionStatus.TIMED_OUT}
                        else "neutral",
                        metadata={"engine": "actions", "fallback_reason": result.detail or None},
                        trace=trace,
                    )
                    return outcome
                action_status = ActionStatus.SUCCEEDED.value
                sentiment = "neutral"
            else:
                # Legacy actions are normalized by Actions.process_command, but
                # keep this branch safe for injected third-party test doubles.
                trace.add(
                    "actions",
                    "failed",
                    reason="invalid_action_result",
                    latency_ms=actions_latency_ms,
                )
                outcome = self.outcome_builder.build(
                    "I could not complete that action.",
                    ActionStatus.FAILED.value,
                    sentiment="negative",
                    metadata={"engine": "actions", "fallback_reason": "invalid_action_result"},
                    trace=trace,
                )
                return outcome

            final_response = response_collector.get_response() or "Done."
            self._append_conversation(append_conversation_fn, context.raw_text, final_response)
            metadata.setdefault("risk_tier", risk_tier)
            metadata.setdefault("policy_decision", policy_decision or action_status)
            outcome = self.outcome_builder.build(
                final_response,
                action_status,
                sentiment=sentiment,
                metadata=metadata,
                trace=trace,
            )
            return outcome
        except Exception as exc:
            logger.exception("Error executing command via orchestrator")
            trace.add("orchestrator", "failed", reason=type(exc).__name__)
            outcome = self.outcome_builder.build(
                "I encountered an internal error processing that command.",
                ActionStatus.FAILED.value,
                sentiment="negative",
                metadata={"engine": "error", "fallback_reason": type(exc).__name__},
                trace=trace,
            )
            return outcome
        finally:
            latency_ms = (time.perf_counter() - started) * 1000
            if outcome is not None:
                outcome.metadata["latency_ms"] = latency_ms
                tool_calls = outcome.metadata.get("tool_calls")
                log_audit_event(
                    command=query,
                    action_status=outcome.action_status,
                    response=outcome.response,
                    engine=outcome.metadata.get("engine", "unknown"),
                    sentiment=outcome.sentiment,
                    confidence=outcome.metadata.get("confidence"),
                    intent=outcome.metadata.get("intent"),
                    latency_ms=latency_ms,
                    confirmation_phrase=context.confirmation_phrase,
                    risk_tier=outcome.metadata.get("risk_tier"),
                    policy_decision=outcome.metadata.get("policy_decision"),
                    model_id=outcome.metadata.get("model_id"),
                    tool_calls_attempted=list(tool_calls) if isinstance(tool_calls, list) else None,
                    guardrail_flags=outcome.metadata.get("guardrail_flags"),
                    command_id=outcome.metadata.get("command_id") or command_id,
                )

    @staticmethod
    def _memory_summary(memory_summary_fn: Optional[Callable[[], str]]) -> str:
        if memory_summary_fn is None:
            return ""
        try:
            return memory_summary_fn()
        except Exception:
            logger.exception("Failed to read conversation summary")
            return ""

    @staticmethod
    def _knowledge_context(knowledge_context_fn: Optional[Callable[[str], str]], query: str) -> str:
        if knowledge_context_fn is None:
            return ""
        try:
            return knowledge_context_fn(query)
        except Exception:
            logger.exception("Failed to retrieve local document context")
            return ""

    @staticmethod
    def _append_conversation(append_fn, query: str, response: str) -> None:
        if append_fn is None:
            return
        try:
            append_fn(query, response)
        except Exception:
            logger.exception("Failed to write conversation to memory store")
