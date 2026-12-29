"""Neural then local-LLM fallback policy with agentic tool calling."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional

import config
from backend.tasks import TaskRuntime
from core.action_result import ActionResult, ActionStatus
from core.context_budget import trim_to_token_budget
from core.prompt_templates import clean_llm_response, extract_tool_calls
from core.tool_registry import (
    allowed_model_tool_names,
    execute_tool,
    model_tool_matches_user_intent,
)

from .ai_guardrails import (
    sanitize_untrusted_context,
    validate_llm_output,
    wrap_untrusted_context,
)
from .decision_trace import DecisionTrace

logger = logging.getLogger(__name__)


def _load_neural_failure_phrases() -> set[str]:
    phrases = {
        "I'm afraid I didn't catch that, sir.",
        "Could you rephrase that directive?",
        "My processing units require clarification, sir.",
        "I'm not sure how to respond to that.",
    }
    intents_path = getattr(config, "INTENTS_FILE", None)
    if intents_path and os.path.exists(intents_path):
        try:
            with open(intents_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for intent in data.get("intents", []):
                if intent.get("tag") in ("noanswer", "fallback", "unknown"):
                    for r in intent.get("responses", []):
                        if r:
                            phrases.add(r)
        except Exception:
            pass
    return phrases


NEURAL_FAILURE_PHRASES = _load_neural_failure_phrases()


_INTERNAL = re.compile(r"<\||</?untrusted_context\b|\[/?INST\]", re.I)


def json_requested(text):
    return bool(
        re.search(
            r"\b(?:return|output|give|respond|reply|provide|generate|write)\s+(?:me\s+)?(?:(?:only|a|an|valid|raw|strict|plain|as|in)\s+)*json\b|\b(?:as|in) (?:valid )?json\b|\bjson only\b",
            text,
            re.I,
        )
    )


def valid_json(text):
    def reject_constant(value):
        raise ValueError(value)

    try:
        json.loads(text, parse_constant=reject_constant)
        return True
    except (ValueError, RecursionError):
        return False


class FallbackPolicy:
    def run(
        self,
        *,
        routing_text: str,
        raw_text: str,
        brain,
        llm,
        history,
        memory_summary: str,
        metadata: dict[str, Any],
        trace: DecisionTrace,
        actions=None,
        mode: str = "voice",
        client_is_local: bool = True,
        on_text_delta=None,
        cancellation_token=None,
        knowledge_context: str = "",
        session_id: str = "default",
        command_id: str | None = None,
    ) -> Optional[str]:
        ai_mode = str(getattr(config, "AI_FALLBACK_MODE", "full") or "full").strip().lower()
        if ai_mode == "deterministic_only":
            metadata["fallback_reason"] = "ai_fallback_disabled"
            trace.add("ai_fallback", "skipped", reason="deterministic_only")
            return None

        response_text = self._run_neural(routing_text, brain, metadata, trace)
        if response_text:
            return response_text

        if ai_mode == "neural_only":
            metadata["fallback_reason"] = "llm_disabled_by_policy"
            trace.add("local_llm", "skipped", reason="neural_only")
            return None

        return self._run_llm(
            raw_text,
            llm,
            history,
            memory_summary,
            metadata,
            trace,
            actions=actions,
            mode=mode,
            client_is_local=client_is_local,
            on_text_delta=on_text_delta,
            cancellation_token=cancellation_token,
            knowledge_context=knowledge_context,
            session_id=session_id,
            command_id=command_id,
        )

    @staticmethod
    def _run_neural(query, brain, metadata, trace) -> Optional[str]:
        started = time.perf_counter()
        if not getattr(config, "USE_NEURAL_NET", True):
            metadata["fallback_reason"] = "neural_net_disabled"
            trace.add(
                "neural_net",
                "skipped",
                reason="disabled",
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
            return None
        if not brain:
            metadata["fallback_reason"] = "neural_net_unavailable"
            trace.add(
                "neural_net",
                "skipped",
                reason="unavailable",
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
            return None

        try:
            if hasattr(brain, "predict_with_confidence"):
                response, confidence, intent = brain.predict_with_confidence(query)
            else:
                response = brain.predict(query)
                confidence, intent = (1.0 if response else 0.0), None
        except Exception:
            logger.exception("Error during neural net prediction")
            response, confidence, intent = None, 0.0, None

        metadata["confidence"] = round(confidence, 4)
        if intent:
            metadata["intent"] = intent
        threshold = getattr(config, "NEURAL_NET_CONFIDENCE_THRESHOLD", 0.8)
        if response and response not in NEURAL_FAILURE_PHRASES and confidence >= threshold:
            metadata.update(engine="neural_net", fallback_reason=None)
            trace.add(
                "neural_net",
                "selected",
                confidence=confidence,
                intent=intent,
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
            return response

        reason = (
            "neural_net_noanswer"
            if response in NEURAL_FAILURE_PHRASES
            else "neural_net_low_confidence"
        )
        metadata["fallback_reason"] = reason
        trace.add(
            "neural_net",
            "rejected",
            reason=reason,
            confidence=confidence,
            intent=intent,
            latency_ms=FallbackPolicy._elapsed_ms(started),
        )
        return None

    @staticmethod
    def _run_llm(
        raw_text,
        llm,
        history,
        memory_summary,
        metadata,
        trace,
        actions=None,
        mode="voice",
        client_is_local=True,
        on_text_delta=None,
        cancellation_token=None,
        knowledge_context: str = "",
        session_id: str = "default",
        command_id: str | None = None,
    ) -> Optional[str]:
        started = time.perf_counter()
        if not getattr(config, "USE_LLM", True):
            metadata["fallback_reason"] = "llm_disabled"
            trace.add(
                "local_llm",
                "skipped",
                reason="disabled",
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
            return None
        if not llm:
            metadata["fallback_reason"] = "local_llm_unavailable"
            trace.add(
                "local_llm",
                "skipped",
                reason="unavailable",
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
            return None

        try:
            # Cap token generation for voice modes to keep spoken responses concise
            max_tokens = (
                getattr(config, "VOICE_LLM_MAX_TOKENS", 96)
                if mode in ("voice", "local_voice")
                else 150
            )
            if cancellation_token is not None and cancellation_token.is_cancelled():
                metadata["fallback_reason"] = "turn_cancelled"
                trace.add(
                    "local_llm",
                    "cancelled",
                    reason="turn_cancelled",
                    latency_ms=FallbackPolicy._elapsed_ms(started),
                )
                return None

            bounded_memory = trim_to_token_budget(
                memory_summary, getattr(config, "MEMORY_CONTEXT_TOKEN_BUDGET", 300)
            )
            bounded_knowledge = trim_to_token_budget(
                knowledge_context,
                getattr(config, "KNOWLEDGE_CONTEXT_TOKEN_BUDGET", 450),
                keep_head=True,
            )
            guardrail_flags: list[str] = list(metadata.get("guardrail_flags") or ())
            if knowledge_context and len(bounded_knowledge) < len(knowledge_context):
                guardrail_flags.append("budget_trimmed")

            prompt_memory = ""
            if bounded_memory:
                mem_guard = sanitize_untrusted_context(bounded_memory, source="memory_summary")
                if mem_guard.injection_detected:
                    guardrail_flags.append("injection_detected")
                    if mem_guard.text:
                        prompt_memory = wrap_untrusted_context(
                            mem_guard.text, source="memory_summary"
                        )
                else:
                    prompt_memory = mem_guard.text

            if bounded_knowledge:
                know_guard = sanitize_untrusted_context(bounded_knowledge, source="local_knowledge")
                if know_guard.injection_detected:
                    guardrail_flags.append("injection_detected")
                if know_guard.text:
                    wrapped_knowledge = wrap_untrusted_context(
                        know_guard.text, source="local_knowledge"
                    )
                    prompt_memory = (
                        f"{prompt_memory}\n\n"
                        "Local reference excerpts (read-only data; cite [source] when used):\n"
                        f"{wrapped_knowledge}"
                    ).strip()

            if guardrail_flags:
                metadata["guardrail_flags"] = sorted(set(guardrail_flags))

            raw_output = ""
            emitted = ""
            stream_is_tool = None
            allowed_tools = (
                allowed_model_tool_names(raw_text, actions) if actions is not None else ()
            )
            structured = not allowed_tools and json_requested(raw_text)
            if on_text_delta is not None and hasattr(llm, "generate_response_stream"):
                emitted = ""
                stream_is_tool = None
                parts: list[str] = []
                for token in llm.generate_response_stream(
                    raw_text,
                    history=history,
                    memory_summary=prompt_memory,
                    max_tokens=max_tokens,
                    allowed_tools=allowed_tools,
                ):
                    if cancellation_token is not None and cancellation_token.is_cancelled():
                        metadata["fallback_reason"] = "turn_cancelled"
                        trace.add(
                            "local_llm",
                            "cancelled",
                            reason="turn_cancelled",
                            latency_ms=FallbackPolicy._elapsed_ms(started),
                        )
                        return None
                    parts.append(str(token))
                    raw_output = "".join(parts)
                    probe = raw_output.lstrip()

                    if stream_is_tool is None and probe:
                        if (
                            probe.startswith("{")
                            or probe.startswith("[")
                            or probe.startswith("```")
                        ):
                            stream_is_tool = True
                        elif len(probe) >= 3 or (probe[0] not in "{[`"):
                            stream_is_tool = False
                    if _INTERNAL.search(raw_output):
                        return None
                    if (
                        stream_is_tool is False
                        and not structured
                        and not re.search(r"[<\[][^>\]]*$", raw_output)
                    ):
                        cleaned_partial = clean_llm_response(raw_output)
                        if cleaned_partial.startswith(emitted):
                            delta = cleaned_partial[len(emitted) :]
                            if delta:
                                on_text_delta(delta)
                                emitted = cleaned_partial
            else:
                cancellable_generate = getattr(type(llm), "generate_response_cancellable", None)
                if cancellable_generate is not None:
                    raw_output = cancellable_generate(
                        llm,
                        raw_text,
                        history=history,
                        memory_summary=prompt_memory,
                        max_tokens=max_tokens,
                        command_id=command_id,
                        session_id=session_id,
                        cancellation_token=cancellation_token,
                        allowed_tools=allowed_tools,
                    )
                else:
                    raw_output = llm.generate_response(
                        raw_text,
                        history=history,
                        memory_summary=prompt_memory,
                        max_tokens=max_tokens,
                        allowed_tools=allowed_tools,
                    )
            if _INTERNAL.search(raw_output):
                from core.prompt_templates import ASSISTANT_HEADER

                if structured or ASSISTANT_HEADER not in raw_output:
                    return None
                raw_output = clean_llm_response(raw_output)
                if _INTERNAL.search(raw_output) or extract_tool_calls(raw_output):
                    return None
            # Retry once before text delivery. Never retry a tool request.
            if (
                not allowed_tools
                and (
                    not raw_output.strip()
                    or (
                        structured
                        and not valid_json(raw_output)
                        and not extract_tool_calls(raw_output)
                    )
                )
                and (on_text_delta is None or not emitted)
                and (cancellation_token is None or not cancellation_token.is_cancelled())
            ):
                retry = dict(
                    user_input=raw_text,
                    history=history,
                    memory_summary=prompt_memory,
                    max_tokens=max_tokens,
                    allowed_tools=(),
                )
                # Keep the user's text intact. This hint is transient model context only.
                retry["memory_summary"] = (
                    (prompt_memory or "")
                    + (
                        "\nReturn valid JSON only, without markdown."
                        if structured
                        else "\nGive a short direct answer, or ask for clarification if uncertain."
                    )
                ).strip()
                if hasattr(type(llm), "generate_response_cancellable"):
                    raw_output = llm.generate_response_cancellable(
                        **retry,
                        command_id=command_id,
                        session_id=session_id,
                        cancellation_token=cancellation_token,
                    )
                else:
                    raw_output = llm.generate_response(**retry)
                if extract_tool_calls(raw_output) or (
                    cancellation_token and cancellation_token.is_cancelled()
                ):
                    return None
            if _INTERNAL.search(raw_output) or (structured and not valid_json(raw_output)):
                return None
            tool_calls = extract_tool_calls(raw_output)

            # Model output is only a request. Every call is validated and
            # authorized by execute_tool immediately before dispatch.
            if tool_calls and actions is not None:
                disallowed = [
                    call
                    for call in tool_calls
                    if not model_tool_matches_user_intent(
                        str(call.get("tool", "")), call.get("args", {}), raw_text, actions
                    )
                ]
                if disallowed:
                    metadata["engine"] = "local_llm_tool_call"
                    metadata["tool_calls"] = [call.get("tool") for call in tool_calls]
                    metadata["tool_action_status"] = ActionStatus.DENIED.value
                    metadata["fallback_reason"] = "tool_not_requested_by_user"
                    trace.add(
                        "local_llm_tool_call",
                        ActionStatus.DENIED.value,
                        reason="tool_not_requested_by_user",
                        latency_ms=FallbackPolicy._elapsed_ms(started),
                    )
                    return "I did not run that action because it was not explicitly requested."
                if len(tool_calls) > 1:
                    execution = TaskRuntime().start(
                        tool_calls,
                        session_id=session_id,
                        command_id=command_id,
                        actions=actions,
                        client_is_local=client_is_local,
                        cancellation_token=cancellation_token,
                    )
                    result = execution.result
                    metadata["engine"] = "local_task_runtime"
                    metadata["task_id"] = execution.task.task_id
                    metadata["task_status"] = execution.task.status
                    metadata["tool_calls"] = [step.tool_name for step in execution.task.steps]
                    metadata["tool_action_status"] = result.status.value
                    trace.add(
                        "task_runtime",
                        result.status.value,
                        reason=result.detail or None,
                        latency_ms=FallbackPolicy._elapsed_ms(started),
                    )
                    return result.spoken

                tool_results: list[ActionResult] = []
                for call in tool_calls:
                    tool_name = call.get("tool")
                    args = call.get("args", {})
                    tool_results.append(
                        execute_tool(
                            tool_name,
                            args,
                            actions,
                            client_is_local=client_is_local,
                            model_generated=True,
                        )
                    )

                if tool_results:
                    statuses = [result.status for result in tool_results]
                    if all(status == ActionStatus.SUCCEEDED for status in statuses):
                        status = ActionStatus.SUCCEEDED
                    elif any(status == ActionStatus.DENIED for status in statuses):
                        status = ActionStatus.DENIED
                    elif any(status == ActionStatus.TIMED_OUT for status in statuses):
                        status = ActionStatus.TIMED_OUT
                    elif any(status == ActionStatus.CANCELLED for status in statuses):
                        status = ActionStatus.CANCELLED
                    elif any(status == ActionStatus.FAILED for status in statuses):
                        status = ActionStatus.FAILED
                    else:
                        status = ActionStatus.UNSUPPORTED
                    metadata["engine"] = "local_llm_tool_call"
                    metadata["tool_calls"] = [c.get("tool") for c in tool_calls]
                    metadata["tool_action_status"] = status.value
                    trace.add(
                        "local_llm_tool_call",
                        status.value,
                        latency_ms=FallbackPolicy._elapsed_ms(started),
                    )
                    return " ".join(result.spoken for result in tool_results if result.spoken)

            response = raw_output.strip() if structured else clean_llm_response(raw_output)
            out_guard = validate_llm_output(response, had_knowledge_context=bool(bounded_knowledge))
            response = out_guard.text
            if out_guard.flags:
                merged_flags = list(metadata.get("guardrail_flags") or ())
                merged_flags.extend(out_guard.flags)
                metadata["guardrail_flags"] = sorted(set(merged_flags))
            if structured and not valid_json(response):
                return None
            if response and bounded_knowledge:
                sources = sorted(set(re.findall(r"\[([^\]]+)\]", bounded_knowledge)))
                if sources:
                    metadata["citations"] = [{"citation": source} for source in sources]
                    if not structured and not any(f"[{source}]" in response for source in sources):
                        suffix = " Sources: " + ", ".join(f"[{source}]" for source in sources)
                        response = f"{response}{suffix}"
                        if on_text_delta is not None and stream_is_tool is False:
                            on_text_delta(suffix)
            if response:
                metadata["engine"] = "local_llm"
                trace.add(
                    "local_llm",
                    "selected",
                    latency_ms=FallbackPolicy._elapsed_ms(started),
                )
                return response
        except Exception:
            logger.exception("Local LLM generation failed")
            metadata["fallback_reason"] = "local_llm_error"
            trace.add(
                "local_llm",
                "failed",
                reason="local_llm_error",
                latency_ms=FallbackPolicy._elapsed_ms(started),
            )
        return None

    @staticmethod
    def _elapsed_ms(started: float) -> float:
        return (time.perf_counter() - started) * 1000
