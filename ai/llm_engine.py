import logging
import os
import threading
from typing import Any, Optional

from ai.accelerator import load_native

try:
    from gpt4all import GPT4All
except (ImportError, OSError, RuntimeError):
    GPT4All = None

try:
    from llama_cpp import Llama
except (ImportError, OSError, RuntimeError):
    Llama = None

import config
from core.prompt_templates import (
    build_local_prompt,
    clean_llm_response,
    extract_tool_calls,
    get_system_prompt,
)

logger = logging.getLogger(__name__)


class LLMEngine:
    def __init__(
        self, model_path: str, *, backend=None, device=None, context=None, gpu_layers=None
    ):
        if not os.path.isfile(model_path):
            raise FileNotFoundError("Local GGUF missing")
        self.model_filename = os.path.basename(model_path)
        self._lock = threading.Lock()
        backend = backend or config.LLM_BACKEND
        device = device or config.LLM_DEVICE
        context = int(context or config.LLM_CONTEXT_SIZE)
        if (
            backend not in ("auto", "llama_cpp", "gpt4all")
            or device not in ("cpu", "gpu", "auto")
            or context not in (2048, 4096)
        ):
            raise ValueError("Invalid local inference configuration")
        self.llm: Any = None
        if backend != "gpt4all" and Llama is not None:
            try:
                self.llm, self._runtime = load_native(
                    Llama, model_path, device, context, str(gpu_layers or config.LLM_GPU_LAYERS)
                )
                self._backend = "llama_cpp"
                return
            except (OSError, RuntimeError, MemoryError, ValueError):
                if backend != "auto" or device == "gpu":
                    raise
        if backend == "llama_cpp" or GPT4All is None or (backend == "auto" and device == "gpu"):
            raise RuntimeError("Requested local backend unavailable")
        target = "cpu" if device == "auto" else device
        self.llm = GPT4All(
            model_name=self.model_filename,
            model_path=os.path.dirname(os.path.abspath(model_path)),
            allow_download=False,
            device=target,
            n_ctx=context,
        )
        self._backend = "gpt4all"
        reported = getattr(self.llm, "device", None)
        if target == "gpu" and (not reported or str(reported).lower() == "cpu"):
            raise RuntimeError("GPT4All GPU unverified")
        self._runtime = dict(
            backend=self._backend,
            device=reported or "cpu",
            fallback_reason="native_unavailable" if backend == "auto" else None,
        )

    def runtime_device(self):
        return self._runtime.copy()

    def _tokens(self, user_input, history, memory_summary, limit, tools):
        history = list(history or [])[-5:]
        if (
            self._backend == "llama_cpp"
            and not tools
            and self.llm.metadata.get("tokenizer.chat_template")
        ):
            system = get_system_prompt()
            if memory_summary:
                system += "\nMemory summary:\n" + memory_summary
            messages = [{"role": "system", "content": system}]
            for q, a in history:
                messages.extend(
                    [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
                )
            messages.append({"role": "user", "content": user_input})
            for event in self.llm.create_chat_completion(
                messages=messages, temperature=0, max_tokens=limit, stream=True
            ):
                if event.get("choices"):
                    yield event["choices"][0]["delta"].get("content") or ""
            return
        if self._backend == "gpt4all" and not tools:
            # GPT4All raw generation does not consistently interpret role tokens.
            prompt = get_system_prompt() + "\n"
            if memory_summary:
                prompt += "Memory summary:\n" + memory_summary + "\n"
            for q, a in history:
                prompt += f"Question: {q}\nAnswer: {a}\n"
            prompt += f"Question: {user_input}\nAnswer:"
        else:
            prompt = build_local_prompt(
                self.model_filename,
                user_input,
                history,
                memory_summary=memory_summary,
                include_tools=bool(tools),
                allowed_tools=tools,
            )
        if self._backend == "llama_cpp":
            for chunk in self.llm(prompt=prompt, max_tokens=limit, temperature=0, stream=True):
                if chunk.get("choices"):
                    yield chunk["choices"][0].get("text", "")
        else:
            # GPT4All owns a native worker thread. Stop and drain it before
            # releasing the model lock, including on client cancellation.
            stopped = threading.Event()
            stream = iter(
                self.llm.generate(
                    prompt,
                    max_tokens=limit,
                    temp=0,
                    streaming=True,
                    callback=lambda *_: not stopped.is_set(),
                )
            )
            try:
                for token in stream:
                    yield token
            finally:
                stopped.set()
                for _ in stream:
                    pass

    def generate_response(
        self, user_input, history=None, memory_summary=None, max_tokens=150, allowed_tools=None
    ):
        return clean_llm_response(
            "".join(
                self.generate_response_stream(
                    user_input, history, memory_summary, max_tokens, allowed_tools
                )
            )
        )

    def generate_with_tools(
        self, user_input: str, history=None, memory_summary=None, allowed_tools=None
    ) -> tuple[Optional[list[dict[str, Any]]], str]:
        """
        Generate response with structured tool call parsing.
        Returns (tool_calls, raw_text).
        If tool calls were detected, tool_calls is a list of dicts, otherwise None.
        """
        raw_output = self.generate_response(
            user_input,
            history=history,
            memory_summary=memory_summary,
            allowed_tools=allowed_tools,
        )
        tool_calls = extract_tool_calls(raw_output)
        return tool_calls, raw_output

    def generate_response_stream(
        self,
        user_input: str,
        history=None,
        memory_summary=None,
        max_tokens: int | None = None,
        allowed_tools=None,
    ):
        """Hold only incomplete delimiters so role boundaries cannot leak across chunks."""
        limit = max_tokens or getattr(config, "VOICE_LLM_MAX_TOKENS", 96)
        system_header = "You are Meero, a local AI assistant"
        stops = (
            system_header,
            "\nQuestion:",
            "\nUser:",
            "\nAssistant:",
            "<|eot_id|>",
            "<|im_end|>",
            "<|end|>",
            "<|start_header_id|>",
            "<|user|>",
        )
        if not allowed_tools and "single number only" in user_input.lower():
            stops += ("\n",)
        try:
            with self._lock:
                pending = ""
                started = False
                for token in self._tokens(
                    user_input, history, memory_summary, limit, allowed_tools
                ):
                    if not started and "\n" in stops:
                        token = token.lstrip()
                    started = started or bool(token)
                    pending += token
                    boundary = min(
                        (pending.index(stop) for stop in stops if stop in pending), default=None
                    )
                    if boundary is not None:
                        if boundary:
                            yield pending[:boundary]
                        return
                    hold = max(
                        (
                            i
                            for stop in stops
                            for i in range(1, len(stop))
                            if pending.endswith(stop[:i])
                        ),
                        default=0,
                    )
                    if len(pending) > hold:
                        yield pending[: len(pending) - hold]
                        pending = pending[len(pending) - hold :]
                # Suppress a truncated system header if generation hit its token limit.
                if pending and not (
                    len(pending) >= len("You are Meero") and system_header.startswith(pending)
                ):
                    yield pending
        except Exception:
            logger.exception("LLM generation error (%s)", self._backend)
            yield "I am having trouble accessing my higher brain functions."
