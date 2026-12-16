"""Incremental local voice response stream for one cancellable turn."""

from __future__ import annotations

import base64
import re
import threading
import time
from queue import Empty, Queue
from typing import Callable, Iterator

from backend.schemas import CommandOutcome
from core.action_result import ActionStatus, CancellationToken
from nlu.normalizer import CANCEL_WORDS, CONFIRM_WORDS, normalize_text

_YES = CONFIRM_WORDS
_NO = CANCEL_WORDS


def _cancelled_outcome() -> CommandOutcome:
    return CommandOutcome(
        response="Voice turn cancelled.",
        action_status=ActionStatus.CANCELLED.value,
        sentiment="neutral",
        metadata={"engine": "voice_turn", "fallback_reason": "turn_cancelled"},
    )


def _confirmation_outcome(
    transcript: str, pending_command: str | None
) -> tuple[CommandOutcome | None, bool]:
    if not pending_command:
        return None, False
    normalized = normalize_text(transcript)
    if normalized in _YES:
        return None, True
    if normalized in _NO:
        return (
            CommandOutcome(
                response="Action cancelled.",
                action_status=ActionStatus.CANCELLED.value,
                pending_command=None,
                metadata={"engine": "voice_confirmation"},
            ),
            False,
        )
    return (
        CommandOutcome(
            response="Please say yes to continue or no to cancel.",
            action_status="confirmation_required",
            pending_command=pending_command,
            metadata={"engine": "voice_confirmation"},
        ),
        False,
    )


def _completed_sentences(buffer: str) -> tuple[list[str], str]:
    """Return naturally complete sentences while preserving an unfinished tail."""
    matches = list(re.finditer(r".+?[.!?](?:\s+|$)", buffer, flags=re.DOTALL))
    if not matches:
        return [], buffer
    end = matches[-1].end()
    return [match.group(0).strip() for match in matches if match.group(0).strip()], buffer[end:]


def _command_events(
    command_fn: Callable,
    transcript: str,
    command_kwargs: dict,
    cancellation_token: CancellationToken,
) -> Iterator[tuple[str, object]]:
    """Bridge synchronous local inference to an NDJSON-friendly event iterator."""
    events: Queue[tuple[str, object]] = Queue()

    def emit_text(delta: str) -> None:
        if delta and not cancellation_token.is_cancelled():
            events.put(("text_delta", delta))

    def run() -> None:
        try:
            if cancellation_token.is_cancelled():
                events.put(("outcome", _cancelled_outcome()))
                return
            try:
                outcome = command_fn(
                    transcript,
                    mode="local_voice",
                    on_text_delta=emit_text,
                    cancellation_token=cancellation_token,
                    **command_kwargs,
                )
            except TypeError as exc:
                # Test doubles and optional integrations that predate the
                # Phase 2 callback continue to work without losing policy.
                if "unexpected keyword argument" not in str(exc):
                    raise
                outcome = command_fn(transcript, mode="local_voice", **command_kwargs)
            events.put(("outcome", outcome))
        except Exception:
            events.put(("error", "command_failed"))

    threading.Thread(target=run, name="meero-voice-turn", daemon=True).start()
    while True:
        if cancellation_token.is_cancelled():
            yield "outcome", _cancelled_outcome()
            return
        try:
            kind, value = events.get(timeout=0.05)
        except Empty:
            continue
        yield kind, value
        if kind in {"outcome", "error"}:
            return


def execute_conversational_stream(
    pipeline,
    audio: bytes,
    command_fn: Callable,
    *,
    synthesize: bool = True,
    audio_mode: str = "chunked",
    fast_ack: bool = False,
    cancellation_token: CancellationToken | None = None,
    **command_kwargs,
) -> Iterator[dict]:
    """Yield transcript, text, and audio events while a local turn is active.

    Only local LLM prose reaches ``text_delta``. Tool-shaped model output is
    held until normal server-side validation and authorization completes.
    """
    cancellation_token = cancellation_token or CancellationToken()
    started = time.perf_counter()
    if cancellation_token.is_cancelled():
        yield {
            "type": "text_final",
            "response": "Voice turn cancelled.",
            "action_status": "cancelled",
        }
        yield {"type": "done"}
        return

    stt_started = time.perf_counter()
    try:
        transcript = pipeline.transcribe(audio)
    except Exception:
        yield {"type": "error", "message": "Local transcription failed"}
        return
    stt_latency = pipeline._elapsed_ms(stt_started)
    yield {
        "type": "trace",
        **pipeline._trace_step(
            "stt",
            "selected",
            provider=getattr(pipeline.stt, "provider", "unknown"),
            latency_ms=stt_latency,
        ),
    }
    if not transcript.strip():
        yield {"type": "error", "message": "No speech was recognized"}
        return
    yield {"type": "transcript", "text": transcript}

    if cancellation_token.is_cancelled():
        yield {
            "type": "text_final",
            "transcript": transcript,
            "response": "Voice turn cancelled.",
            "action_status": "cancelled",
        }
        yield {"type": "done"}
        return

    pending_command = command_kwargs.get("pending_command")
    outcome = None
    confirmed = False
    if pending_command and not command_kwargs.get("confirm"):
        outcome, confirmed = _confirmation_outcome(transcript, pending_command)
    if pending_command and not command_kwargs.get("confirm"):
        if confirmed:
            command_kwargs["confirm"] = True
            yield {"type": "trace", **pipeline._trace_step("voice_confirmation", "confirmed")}
        elif outcome is not None:
            status = outcome.action_status
            yield {"type": "trace", **pipeline._trace_step("voice_confirmation", status)}

    pending_text = ""
    emitted_text = False
    audio_index = 0
    emitted_audio = False
    first_text_emitted = False
    first_audio_emitted = False

    if outcome is None:
        for kind, value in _command_events(
            command_fn, transcript, command_kwargs, cancellation_token
        ):
            if kind == "error":
                yield {"type": "error", "message": "Local command execution failed"}
                return
            if kind == "outcome":
                outcome = value
                break
            if kind != "text_delta" or cancellation_token.is_cancelled():
                continue
            delta = str(value)
            if not delta:
                continue
            emitted_text = True
            yield {"type": "text_delta", "text": delta}
            if not first_text_emitted:
                first_text_emitted = True
                yield {
                    "type": "trace",
                    **pipeline._trace_step(
                        "turn", "first_text", latency_ms=pipeline._elapsed_ms(started)
                    ),
                }
            pending_text += delta
            sentences, pending_text = _completed_sentences(pending_text)
            for sentence in sentences:
                if not synthesize or audio_mode == "none" or cancellation_token.is_cancelled():
                    continue
                try:
                    chunk_audio, provider = pipeline.synthesize_with_provider(sentence)
                except Exception:
                    continue
                emitted_audio = True
                yield {
                    "type": "audio_chunk",
                    "index": audio_index,
                    "total": None,
                    "audio_base64": base64.b64encode(chunk_audio).decode("ascii"),
                    "mime_type": "audio/wav",
                    "provider": provider,
                }
                audio_index += 1
                if not first_audio_emitted:
                    first_audio_emitted = True
                    yield {
                        "type": "trace",
                        **pipeline._trace_step(
                            "turn", "first_audio", latency_ms=pipeline._elapsed_ms(started)
                        ),
                    }

    if outcome is None:
        outcome = (
            _cancelled_outcome()
            if cancellation_token.is_cancelled()
            else CommandOutcome(
                "I am unable to process that request.", "failed", metadata={"engine": "voice_turn"}
            )
        )

    for step in outcome.metadata.get("decision_trace", []):
        yield {"type": "trace", **step}
    yield {
        "type": "text_final",
        "transcript": transcript,
        "response": outcome.response,
        "action_status": outcome.action_status,
        "sentiment": getattr(outcome, "sentiment", "neutral"),
        "pending_command": outcome.pending_command,
        "suggested_action": outcome.suggested_action,
        "metadata": outcome.metadata,
    }

    # Streamed prose already spoke complete sentences.  Synthesize only the
    # unfinished tail; deterministic/tool responses retain existing chunking.
    texts_to_speak: list[str]
    if emitted_text:
        texts_to_speak = [pending_text.strip()] if pending_text.strip() else []
    else:
        texts_to_speak = [outcome.response] if outcome.response else []

    tts_started = time.perf_counter()
    for text in texts_to_speak:
        if not synthesize or audio_mode == "none" or cancellation_token.is_cancelled():
            break
        try:
            if not emitted_text and hasattr(pipeline.tts, "synthesize_stream"):
                chunks = pipeline.tts.synthesize_stream(text, fast_ack=fast_ack)
                for _idx, _total, chunk_audio, provider in chunks:
                    yield {
                        "type": "audio_chunk",
                        "index": audio_index,
                        "total": None,
                        "audio_base64": base64.b64encode(chunk_audio).decode("ascii"),
                        "mime_type": "audio/wav",
                        "provider": provider,
                    }
                    audio_index += 1
                    emitted_audio = True
                    if not first_audio_emitted:
                        first_audio_emitted = True
                        yield {
                            "type": "trace",
                            **pipeline._trace_step(
                                "turn", "first_audio", latency_ms=pipeline._elapsed_ms(started)
                            ),
                        }
            else:
                chunk_audio, provider = pipeline.synthesize_with_provider(text)
                yield {
                    "type": "audio_chunk",
                    "index": audio_index,
                    "total": None,
                    "audio_base64": base64.b64encode(chunk_audio).decode("ascii"),
                    "mime_type": "audio/wav",
                    "provider": provider,
                }
                audio_index += 1
                emitted_audio = True
                if not first_audio_emitted:
                    first_audio_emitted = True
                    yield {
                        "type": "trace",
                        **pipeline._trace_step(
                            "turn", "first_audio", latency_ms=pipeline._elapsed_ms(started)
                        ),
                    }
        except Exception:
            yield {
                "type": "trace",
                **pipeline._trace_step(
                    "tts",
                    "unavailable",
                    reason="provider_unavailable",
                    latency_ms=pipeline._elapsed_ms(tts_started),
                ),
            }
            break

    if emitted_audio:
        yield {
            "type": "trace",
            **pipeline._trace_step("tts", "selected", latency_ms=pipeline._elapsed_ms(tts_started)),
        }
    yield {"type": "done"}
