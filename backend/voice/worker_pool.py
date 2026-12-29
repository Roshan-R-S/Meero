"""Spawn-safe single-provider workers for blocking local voice inference."""

from __future__ import annotations

import json
import multiprocessing
import os
import queue
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

import config
from core.action_result import ActionCancelled, CancellationToken


def _voice_worker_main(kind: str, provider: str, input_queue, output_queue) -> None:
    parent = multiprocessing.parent_process()
    if parent is not None and os.name == "nt":

        def stop_on_parent_exit():
            parent.join()
            os._exit(0)

        threading.Thread(target=stop_on_parent_exit, daemon=True).start()
    if kind == "stt":
        from .stt_service import STTService

        service = STTService(provider)
    elif kind == "tts":
        from .tts_service import TTSService

        service = TTSService(provider)
    elif kind == "llm":
        from ai.llm_engine import LLMEngine

        service = LLMEngine(provider)
    elif kind == "test":
        service = None
    else:
        raise RuntimeError("unsupported_voice_worker")

    while True:
        job = input_queue.get()
        if job is None:
            return
        job_id, operation, payload, _metadata = job
        try:
            if operation == "device" and kind == "llm":
                result = service.runtime_device()
            elif operation == "ping":
                if kind == "stt" and provider == "vosk":
                    service._get_vosk_model()
                if kind == "tts" and provider == "xtts" and config.VOICE_CLONE_REFERENCE_AUDIOS:
                    model = service._get_xtts_model()
                    refs = [
                        os.path.realpath(p)
                        for p in config.VOICE_CLONE_REFERENCE_AUDIOS
                        if os.path.isfile(p)
                    ]
                    if refs:
                        service._get_xtts_latents(model, refs)
                result = True
            elif operation == "transcribe":
                result = service.transcribe(payload)
            elif operation == "synthesize":
                result = service.synthesize_with_provider(payload)
            elif operation == "generate":
                result = service.generate_response(**payload)
            elif operation == "generate_stream":
                for token in service.generate_response_stream(**payload):
                    output_queue.put((job_id, True, ("delta", token)), timeout=5)
                output_queue.put((job_id, True, ("done", None)), timeout=5)
                continue
            elif kind == "test" and operation == "sleep":
                time.sleep(float(payload))
                result = "finished"
            elif kind == "test" and operation == "echo":
                result = payload
            else:
                raise RuntimeError("unsupported_voice_operation")
            output_queue.put((job_id, True, result), timeout=1)
        except Exception as exc:
            output_queue.put((job_id, False, (type(exc).__name__, str(exc))), timeout=1)


@dataclass(frozen=True)
class VoiceJobContext:
    command_id: str
    session_id: str
    deadline: float


class SupervisedVoiceWorker:
    """One warm worker with bounded queues and hard replacement on cancellation."""

    def __init__(self, kind: str, provider: str):
        self.kind = kind
        self.provider = provider
        self._ctx = multiprocessing.get_context("spawn")
        self._process = None
        self._input = None
        self._output = None
        self._job_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()

    def _ensure_started(self) -> None:
        with self._lifecycle_lock:
            if self._process is not None and self._process.is_alive():
                return
            self._input = self._ctx.Queue(maxsize=1)
            self._output = self._ctx.Queue(maxsize=64)
            self._process = self._ctx.Process(
                target=_voice_worker_main,
                args=(self.kind, self.provider, self._input, self._output),
                name=f"meero-{self.kind}-{self.provider}",
                daemon=True,
            )
            self._process.start()

    def _validate_payload(self, payload: Any) -> None:
        max_payload = int(getattr(config, "VOICE_WORKER_MAX_PAYLOAD_BYTES", 20 * 1024 * 1024))
        if isinstance(payload, bytes):
            payload_size = len(payload)
        elif isinstance(payload, str):
            payload_size = len(payload.encode("utf-8"))
        else:
            payload_size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if payload_size > max_payload:
            raise ValueError("Voice worker payload exceeds the configured limit")

    def call(
        self,
        operation: str,
        payload: Any,
        *,
        command_id: str | None = None,
        session_id: str | None = None,
        timeout: float,
        cancellation_token: CancellationToken | None = None,
    ) -> Any:
        self._validate_payload(payload)
        deadline = time.monotonic() + timeout
        context = VoiceJobContext(
            command_id=command_id or uuid.uuid4().hex,
            session_id=session_id or "default",
            deadline=deadline,
        )
        job_id = uuid.uuid4().hex
        with self._job_lock:
            self._ensure_started()
            input_q = self._input
            output_q = self._output
            try:
                input_q.put((job_id, operation, payload, context.__dict__), timeout=0.1)
            except (queue.Full, AttributeError, ValueError) as exc:
                raise RuntimeError("Voice worker queue is full") from exc
            while True:
                if cancellation_token is not None and cancellation_token.is_cancelled():
                    self._replace_after_grace()
                    raise ActionCancelled("voice_job_cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate()
                    raise TimeoutError("Voice worker deadline exceeded")
                try:
                    result_job_id, succeeded, result = output_q.get(timeout=min(0.05, remaining))
                except queue.Empty:
                    continue
                if result_job_id != job_id:
                    continue
                if succeeded:
                    return result
                error_type, message = result
                raise RuntimeError(f"{error_type}: {message}")

    def stream(
        self,
        operation: str,
        payload: Any,
        *,
        command_id: str | None = None,
        session_id: str | None = None,
        timeout: float,
        cancellation_token: CancellationToken | None = None,
    ):
        self._validate_payload(payload)
        deadline = time.monotonic() + timeout
        context = VoiceJobContext(
            command_id=command_id or uuid.uuid4().hex,
            session_id=session_id or "default",
            deadline=deadline,
        )
        job_id = uuid.uuid4().hex
        with self._job_lock:
            self._ensure_started()
            input_q = self._input
            output_q = self._output
            try:
                input_q.put((job_id, operation, payload, context.__dict__), timeout=0.1)
            except (queue.Full, AttributeError, ValueError) as exc:
                raise RuntimeError("Voice worker queue is full") from exc
            while True:
                if cancellation_token is not None and cancellation_token.is_cancelled():
                    self._replace_after_grace()
                    raise ActionCancelled("voice_job_cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate()
                    raise TimeoutError("Voice worker deadline exceeded")
                try:
                    result_job_id, succeeded, result = output_q.get(timeout=min(0.05, remaining))
                except queue.Empty:
                    continue
                if result_job_id != job_id:
                    continue
                if not succeeded:
                    error_type, message = result
                    raise RuntimeError(f"{error_type}: {message}")
                kind, value = result
                if kind == "done":
                    return
                if kind == "delta" and value:
                    yield value

    def _replace_after_grace(self) -> None:
        with self._lifecycle_lock:
            process = self._process
        if process is not None:
            process.join(timeout=0.25)
        self._terminate()

    def _terminate(self) -> None:
        with self._lifecycle_lock:
            process = self._process
            if process is not None and process.is_alive():
                process.terminate()
                process.join(timeout=1)
                if process.is_alive() and hasattr(process, "kill"):
                    process.kill()
                    process.join(timeout=1)
            for work_queue in (self._input, self._output):
                if work_queue is not None:
                    try:
                        work_queue.close()
                        work_queue.join_thread()
                    except Exception:
                        pass
            self._process = None
            self._input = None
            self._output = None

    def close(self) -> None:
        with self._lifecycle_lock:
            input_q = self._input
            process = self._process
        if input_q is not None:
            try:
                input_q.put_nowait(None)
            except (queue.Full, OSError, ValueError):
                pass
        if process is not None:
            process.join(timeout=1)
        self._terminate()


class SupervisedLocalLLM:
    """Spawn-isolated proxy for blocking GPT4All/llama.cpp generation."""

    def __init__(self, model_path: str):
        self.model_filename = os.path.basename(model_path)
        self._worker = SupervisedVoiceWorker("llm", model_path)

    def runtime_device(self):
        return self._worker.call("device", "", timeout=5)

    def warm(self) -> None:
        self._worker.call(
            "ping",
            "",
            timeout=float(getattr(config, "LLM_STARTUP_TIMEOUT_SECONDS", 180)),
        )

    def generate_response_cancellable(
        self,
        user_input: str,
        *,
        history=None,
        memory_summary=None,
        max_tokens: int = 150,
        allowed_tools=None,
        command_id: str | None = None,
        session_id: str | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> str:
        return self._worker.call(
            "generate",
            {
                "user_input": user_input,
                "history": history or [],
                "memory_summary": memory_summary,
                "max_tokens": max_tokens,
                "allowed_tools": allowed_tools,
            },
            command_id=command_id,
            session_id=session_id,
            cancellation_token=cancellation_token,
            timeout=float(getattr(config, "LLM_TIMEOUT_SECONDS", 60)),
        )

    def generate_response(
        self, user_input: str, history=None, memory_summary=None, max_tokens=150, allowed_tools=None
    ):
        return self.generate_response_cancellable(
            user_input,
            history=history,
            memory_summary=memory_summary,
            max_tokens=max_tokens,
            allowed_tools=allowed_tools,
        )

    def generate_response_stream(
        self,
        user_input: str,
        history=None,
        memory_summary=None,
        max_tokens: int | None = None,
        allowed_tools=None,
        cancellation_token: CancellationToken | None = None,
    ):
        yield from self._worker.stream(
            "generate_stream",
            {
                "user_input": user_input,
                "history": history or [],
                "memory_summary": memory_summary,
                "max_tokens": max_tokens or getattr(config, "VOICE_LLM_MAX_TOKENS", 96),
                "allowed_tools": allowed_tools,
            },
            cancellation_token=cancellation_token,
            timeout=float(getattr(config, "LLM_TIMEOUT_SECONDS", 60)),
        )

    def close(self) -> None:
        self._worker.close()
