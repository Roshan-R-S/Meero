import asyncio
import concurrent.futures
import logging
import os
import threading
import time
import uuid
import base64
import json
from datetime import datetime
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    _sentiment_available = True
except Exception:
    SentimentIntensityAnalyzer = None
    _sentiment_available = False

import core.memory_store as memory_store
from core.document_retrieval import LocalDocumentRetriever
from core.fact_store import FactStore
from core.context_budget import trim_to_token_budget
from core.actions import Actions
from core.response_collector import ResponseCollector

from .approvals import ApprovalStore
from .integrations import IntegrationDraftStore
from .perception import EvidenceStore, PerceptionService, PerceptionUnavailable, ScopedApprovalStore
from .workflows import BrowserWorkflowService, BrowserWorkflowValidationError
from .tasks import TaskRuntime
from .command_registry import CommandRegistry
from .command_service import execute_command
from .schemas import CommandOutcome
from .middleware import auth as auth_middleware
from .middleware import rate_limit as rate_limit_middleware
from .middleware.errors import global_exception_handler
from .voice import LocalVoicePipeline
from .voice.audio_utils import AudioValidationError
from .voice.conversational_stream import execute_conversational_stream
from .voice.turn_state import VoiceTurnRegistry
from .voice.wake_word import LocalWakeWordDetector
from .voice.schemas import SynthesisRequest, SynthesisStreamRequest, TranscriptionResponse, VoiceCommandResponse
from .voice.stt_service import STTUnavailableError
from .voice.tts_service import TTSUnavailableError

try:
    from ai.neural_net import NeuralNet
except Exception:
    NeuralNet = None

try:
    from ai.llm_engine import LLMEngine
except Exception:
    LLMEngine = None
import config

FastAPILimiter = rate_limit_middleware.FastAPILimiter
RateLimiter = rate_limit_middleware.RateLimiter

try:
    from prometheus_client import Counter, Histogram, CONTENT_TYPE_LATEST, generate_latest
    _PROMETHEUS_AVAILABLE = True
except Exception:
    Counter = None
    Histogram = None
    CONTENT_TYPE_LATEST = "text/plain; charset=utf-8"
    generate_latest = None
    _PROMETHEUS_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

MODEL_PATH = config.LLM_MODEL_PATH
_state_lock = threading.Lock()
CONVERSATION_HISTORY: dict[str, list[tuple[str, str]]] = {}
_command_registry = CommandRegistry(
    ttl_seconds=getattr(config, "COMMAND_DEDUP_TTL_SECONDS", 300.0),
    max_entries=getattr(config, "COMMAND_DEDUP_MAX_ENTRIES", 256),
)
_approval_store = ApprovalStore(ttl_seconds=getattr(config, "APPROVAL_TTL_SECONDS", 120.0))
_command_admission = threading.BoundedSemaphore(getattr(config, "COMMAND_MAX_IN_FLIGHT", 8))
_command_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=int(os.environ.get("COMMAND_WORKERS", "4")),
    thread_name_prefix="meero-cmd",
)
_voice_executor = concurrent.futures.ThreadPoolExecutor(
    max_workers=getattr(config, "VOICE_WORKERS", 2),
    thread_name_prefix="meero-voice",
)
_voice_admission = threading.BoundedSemaphore(getattr(config, "VOICE_MAX_IN_FLIGHT", 4))
_voice_turns = VoiceTurnRegistry(max_entries=getattr(config, "VOICE_TURN_REGISTRY_MAX", 128))
_task_runtime = TaskRuntime()
_fact_store = FactStore()
_document_retriever = LocalDocumentRetriever()
_evidence_store = EvidenceStore()
_perception_service = PerceptionService(_evidence_store)
_scoped_approvals = ScopedApprovalStore(ttl_seconds=getattr(config, "PERCEPTION_APPROVAL_TTL_SECONDS", 60.0))
_browser_workflows = BrowserWorkflowService(_evidence_store)
_integration_drafts = IntegrationDraftStore()
_RATE_LIMITER_READY = False

if _sentiment_available and SentimentIntensityAnalyzer is not None:
    _sentiment_analyzer = SentimentIntensityAnalyzer()
else:
    _sentiment_analyzer = None

from core.reminder_service import get_reminder_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=_load_brain_background, daemon=True).start()
    threading.Thread(target=_load_llm_background, daemon=True).start()
    threading.Thread(target=_load_tts_background, daemon=True).start()
    threading.Thread(target=_load_vosk_background, daemon=True).start()
    reminder_srv = get_reminder_service()
    reminder_srv.start_daemon()
    await startup_rate_limiter()
    yield
    reminder_srv.stop_daemon()


app = FastAPI(title="Meero Backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.add_exception_handler(Exception, global_exception_handler)

if _PROMETHEUS_AVAILABLE and Counter is not None and Histogram is not None:
    HTTP_REQUESTS_TOTAL = Counter(
        "meero_http_requests_total",
        "Total HTTP requests",
        ["method", "path", "status"],
    )
    HTTP_REQUEST_DURATION = Histogram(
        "meero_http_request_duration_seconds",
        "HTTP request duration in seconds",
        ["method", "path"],
    )


@app.middleware("http")
async def prometheus_middleware(request: Request, call_next):
    if not _PROMETHEUS_AVAILABLE or request.url.path == "/metrics":
        return await call_next(request)

    start = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        elapsed = time.perf_counter() - start
        if _PROMETHEUS_AVAILABLE:
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                path=request.url.path,
                status=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION.labels(
                method=request.method,
                path=request.url.path,
            ).observe(elapsed)


async def startup_rate_limiter():
    global _RATE_LIMITER_READY
    await rate_limit_middleware.initialize()
    _RATE_LIMITER_READY = rate_limit_middleware.ready


async def distributed_rate_limit(request: Request):
    rate_limit_middleware.ready = _RATE_LIMITER_READY
    rate_limit_middleware.FastAPILimiter = FastAPILimiter
    rate_limit_middleware.RateLimiter = RateLimiter
    await rate_limit_middleware.check(request)


brain = None
_brain_status: dict[str, bool | str | None] = {"loading": False, "ready": False, "error": None}


def _load_brain_background():
    """Load NeuralNet in a background thread to reduce startup latency."""
    global brain
    if not getattr(config, "USE_NEURAL_NET", True) or NeuralNet is None:
        _brain_status["error"] = "NeuralNet disabled or not installed"
        return
    _brain_status["loading"] = True
    try:
        brain = NeuralNet()
        _brain_status["ready"] = True
        logger.info("NeuralNet initialized successfully (background).")
    except Exception as e:
        logger.error("Error loading NeuralNet")
        _brain_status["error"] = str(e)
    finally:
        _brain_status["loading"] = False


llm = None
_llm_status = {
    "loading": False,
    "missing": False,
    "ready": False,
    "message": ""
}
voice_pipeline = LocalVoicePipeline()
local_wake_detector = LocalWakeWordDetector(voice_pipeline.stt)


def _load_llm_background():
    global llm
    if not getattr(config, "USE_LLM", True) or LLMEngine is None:
        _llm_status["message"] = "LLM disabled in config or not installed."
        return

    if not os.path.exists(MODEL_PATH):
        logger.warning(f"GGUF model file not found at {MODEL_PATH}")
        _llm_status["missing"] = True
        _llm_status["message"] = "Model file not found"
        return

    _llm_status["loading"] = True
    try:
        llm = LLMEngine(MODEL_PATH)
        logger.info("LLM initialized via GPT4All (Standalone).")
        _llm_status["ready"] = True
        _llm_status["loading"] = False
    except Exception as e:
        logger.error("Error loading GPT4All")
        _llm_status["loading"] = False
        _llm_status["message"] = f"Error: {e}"


def _load_tts_background():
    tts = getattr(voice_pipeline, "tts", None)
    if not tts:
        return
    tts._warmup_loading = True
    start_t = time.perf_counter()
    try:
        ref_audios = getattr(config, "VOICE_CLONE_REFERENCE_AUDIOS", [])
        if getattr(config, "VOICE_TTS_PROVIDER", "piper") == "xtts" or ref_audios:
            if hasattr(tts, "_get_xtts_model"):
                model = tts._get_xtts_model()
                valid_refs = [p for p in ref_audios if os.path.exists(p)]
                if valid_refs and hasattr(tts, "_get_xtts_latents"):
                    tts._get_xtts_latents(model, valid_refs)
        tts._warmup_latency_ms = round((time.perf_counter() - start_t) * 1000, 2)
        tts._warmup_error = None
    except Exception as exc:
        tts._warmup_error = str(exc)
        logger.warning("Background TTS pre-warm failed: %s", exc)
    finally:
        tts._warmup_loading = False


def _load_vosk_background():
    stt = getattr(voice_pipeline, "stt", None)
    if stt and hasattr(stt, "_get_vosk_model"):
        try:
            logger.info("Pre-warming Vosk STT model in background...")
            stt._get_vosk_model()
            logger.info("Vosk STT model pre-warmed successfully.")
        except Exception as exc:
            logger.warning("Vosk STT pre-warm failed: %s", exc)


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str = Field(min_length=1, max_length=4_000)
    mode: str = Field(default="voice", max_length=32)
    command_id: Optional[str] = Field(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    approval_token: Optional[str] = Field(default=None, min_length=16, max_length=256)


class VoiceTurnCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class FactUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=2_000)
    provenance: str = Field(default="user", min_length=1, max_length=128)
    confidence: float = Field(default=1.0, ge=0, le=1)

class TaskStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=64, pattern=r"^[a-z_]+$")
    args: dict = Field(default_factory=dict)


class TaskStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    command_id: Optional[str] = Field(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    steps: list[TaskStepRequest] = Field(min_length=1, max_length=8)


class TaskResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")

class ScopedApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    task_id: Optional[str] = Field(default=None, min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class ScopedApprovalTokenRequest(ScopedApprovalRequest):
    approval_token: str = Field(min_length=16, max_length=256)


class OCRRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")


class BrowserWorkflowApprovalRequest(ScopedApprovalRequest):
    url: str = Field(min_length=8, max_length=2_000)


class BrowserWorkflowOpenRequest(BrowserWorkflowApprovalRequest):
    approval_token: str = Field(min_length=16, max_length=256)


class CalendarPreviewRequest(ScopedApprovalRequest):
    title: str = Field(min_length=1, max_length=256)
    starts_at: str = Field(min_length=16, max_length=64)
    ends_at: str = Field(min_length=16, max_length=64)
    notes: str = Field(default="", max_length=4_000)


class MailDraftRequest(ScopedApprovalRequest):
    recipient: str = Field(min_length=3, max_length=320)
    subject: str = Field(min_length=1, max_length=256)
    body: str = Field(default="", max_length=8_000)

class ResponseMetadata(BaseModel):
    engine: str = "unknown"
    confidence: Optional[float] = None
    fallback_reason: Optional[str] = None
    intent: Optional[str] = None
    latency_ms: Optional[float] = None
    decision_trace: list[dict] = Field(default_factory=list)


class CommandResponse(BaseModel):
    response: str
    action_status: str
    sentiment: str = "neutral"
    command_id: str
    approval_token: Optional[str] = None
    metadata: ResponseMetadata = Field(default_factory=ResponseMetadata)


class SettingsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wake_word_enabled: Optional[bool] = None
    voice_rate: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    voice_pitch: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    mic_enabled: Optional[bool] = None
    text_output_enabled: Optional[bool] = None
    show_history: Optional[bool] = None
    text_input_enabled: Optional[bool] = None
    local_voice_enabled: Optional[bool] = None
    browser_speech_fallback_enabled: Optional[bool] = None
    theme: Optional[str] = Field(default=None, pattern="^(meero|edith|ultron)$")


LOCAL_HOSTS = auth_middleware.LOCAL_HOSTS


def _client_host(request: Request) -> str:
    return auth_middleware.client_host(request)


def _is_local_request(request: Request) -> bool:
    return auth_middleware.is_local_request(request)


def require_local_request(request: Request) -> None:
    if not _is_local_request(request):
        raise HTTPException(status_code=403, detail="This endpoint is available only locally")


def require_api_key(x_meero_api_key: Optional[str] = Header(default=None)) -> None:
    auth_middleware.require_api_key(x_meero_api_key)


def require_metrics_access(x_meero_api_key: Optional[str] = Header(default=None)) -> None:
    if not getattr(config, "PROTECT_METRICS", False):
        return
    require_api_key(x_meero_api_key)


def analyze_sentiment(text: str) -> str:
    if _sentiment_analyzer is None:
        return "neutral"

    scores = _sentiment_analyzer.polarity_scores(text)
    compound = scores["compound"]
    if compound >= 0.05:
        return "positive"
    elif compound <= -0.05:
        return "negative"
    return "neutral"


CLIENT_COMMAND_TIMES = {}
RATE_LIMIT_COOLDOWN = getattr(config, "RATE_LIMIT_COOLDOWN", 1.0)


def summarize_conversation(turns, existing_summary=""):
    return memory_store.summarize_turns(
        turns,
        existing_summary=existing_summary,
        max_chars=getattr(config, "MEMORY_SUMMARY_MAX_CHARS", 1200),
    )


def _append_conversation(query: str, response: str, *, session_id: str = "default") -> None:
    max_interactions = getattr(config, "MEMORY_MAX_INTERACTIONS", 20)
    with _state_lock:
        history = CONVERSATION_HISTORY.setdefault(session_id, [])
        history.append((query, response))
        del history[:-max_interactions]
    memory_store.append(
        query,
        response,
        max_interactions=max_interactions,
        summarizer=summarize_conversation,
        session_id=session_id,
    )


def _memory_summary(session_id: str = "default") -> str:
    """Return bounded, session-owned recall for the local fallback model."""
    try:
        summary = memory_store.get_summary(session_id=session_id)
    except Exception:
        logger.exception("Failed to read conversation summary")
        summary = ""
    try:
        facts = _fact_store.list(session_id=session_id, limit=25)
    except Exception:
        logger.exception("Failed to read durable facts")
        facts = []

    fact_context = "\n".join(f"- {fact.key}: {fact.value}" for fact in facts)
    combined = summary
    if fact_context:
        combined = (combined + "\n\nApproved session facts:\n" + fact_context).strip()
    return trim_to_token_budget(
        combined,
        getattr(config, "MEMORY_CONTEXT_TOKEN_BUDGET", 300),
    )


def _knowledge_context(query: str) -> str:
    """Build cited context only when the user explicitly requests local references."""
    lowered = query.casefold()
    reference_terms = (
        "document",
        "documentation",
        "docs",
        "readme",
        "roadmap",
        "architecture",
        "reference",
        "local file",
        "source file",
        "codebase",
    )
    if not any(term in lowered for term in reference_terms):
        return ""
    results = _document_retriever.search(query, limit=3)
    return "\n".join(f"[{result.source}] {result.excerpt}" for result in results)

def _response_from_outcome(
    outcome,
    *,
    command_id: str,
    approval_token: Optional[str] = None,
) -> CommandResponse:
    return CommandResponse(
        response=outcome.response,
        action_status=outcome.action_status,
        sentiment=outcome.sentiment,
        command_id=command_id,
        approval_token=approval_token,
        metadata=ResponseMetadata(
            engine=outcome.metadata.get("engine", "unknown"),
            confidence=outcome.metadata.get("confidence"),
            fallback_reason=outcome.metadata.get("fallback_reason"),
            intent=outcome.metadata.get("intent"),
            latency_ms=outcome.metadata.get("latency_ms"),
            decision_trace=outcome.metadata.get("decision_trace", []),
        ),
    )


@app.get("/")
def read_root():
    return {"status": "Meero is online"}


@app.get("/metrics", dependencies=[Depends(require_metrics_access)])
def metrics():
    if not _PROMETHEUS_AVAILABLE or generate_latest is None:
        return Response(content="Prometheus client unavailable\n", media_type="text/plain")
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post(
    "/command",
    response_model=CommandResponse,
    dependencies=[Depends(distributed_rate_limit), Depends(require_api_key)],
)
async def process_command(payload: CommandRequest, http_request: Request):
    command_id = payload.command_id or uuid.uuid4().hex
    client_identity = _client_host(http_request)
    existing = _command_registry.reserve(session_id=payload.session_id, command_id=command_id)
    if existing is not None:
        return _response_from_outcome(existing, command_id=command_id)

    approval = None
    if payload.approval_token:
        approval = _approval_store.consume(
            payload.approval_token,
            session_id=payload.session_id,
            client_identity=client_identity,
        )
        if approval is None:
            _command_registry.abandon(session_id=payload.session_id, command_id=command_id)
            denied = CommandOutcome(
                response="That approval is invalid, expired, or has already been used.",
                action_status="denied",
                sentiment="negative",
                metadata={"engine": "approval", "fallback_reason": "invalid_approval"},
            )
            return _response_from_outcome(denied, command_id=command_id)

    current_time = time.time()
    with _state_lock:
        stale = [key for key, value in CLIENT_COMMAND_TIMES.items() if current_time - value > RATE_LIMIT_COOLDOWN * 60]
        for key in stale:
            del CLIENT_COMMAND_TIMES[key]
        last_command_time = CLIENT_COMMAND_TIMES.get(client_identity, 0)
        if approval is None and current_time - last_command_time < RATE_LIMIT_COOLDOWN:
            _command_registry.abandon(session_id=payload.session_id, command_id=command_id)
            limited = CommandOutcome(
                response="Rate limit exceeded. Please wait.",
                action_status="rate_limited",
                sentiment="negative",
                metadata={"engine": "rate_limiter", "fallback_reason": "cooldown_active"},
            )
            return _response_from_outcome(limited, command_id=command_id)
        CLIENT_COMMAND_TIMES[client_identity] = current_time
        history_snapshot = list(CONVERSATION_HISTORY.get(payload.session_id, []))

    if not _command_admission.acquire(blocking=False):
        _command_registry.abandon(session_id=payload.session_id, command_id=command_id)
        full = CommandOutcome(
            response="The command queue is full. Please try again shortly.",
            action_status="failed",
            sentiment="negative",
            metadata={"engine": "command_admission", "fallback_reason": "queue_full"},
        )
        return _response_from_outcome(full, command_id=command_id)

    try:
        command = approval.command if approval else payload.command
        logger.info("Processing command mode=%s", payload.mode)
        loop = asyncio.get_running_loop()
        outcome = await loop.run_in_executor(
            _command_executor,
            lambda: execute_command(
                command,
                mode=payload.mode,
                confirm=approval is not None,
                brain=brain,
                llm=llm,
                conversation_history=history_snapshot,
                memory_summary_fn=lambda: _memory_summary(payload.session_id),
                knowledge_context_fn=_knowledge_context,
                append_conversation_fn=None,
                analyze_sentiment_fn=analyze_sentiment,
                client_is_local=_is_local_request(http_request),
                command_id=command_id,
                session_id=payload.session_id,
            ),
        )
        _append_conversation(command, outcome.response, session_id=payload.session_id)
        approval_token = None
        if outcome.action_status == "confirmation_required":
            approval_token = _approval_store.issue(
                command=command,
                session_id=payload.session_id,
                client_identity=client_identity,
            ).token
            # The browser never needs to send a client-carried command back.
            outcome.pending_command = None
            # A repeated initial request should receive a fresh opaque token,
            # not a cached response without an approval token.
            _command_registry.abandon(session_id=payload.session_id, command_id=command_id)
        else:
            _command_registry.complete(
                session_id=payload.session_id,
                command_id=command_id,
                outcome=outcome,
            )
        return _response_from_outcome(outcome, command_id=command_id, approval_token=approval_token)
    except Exception as exc:
        logger.exception("Error processing command")
        failed = CommandOutcome(
            response="I encountered an internal error. Please try again.",
            action_status="failed",
            sentiment="negative",
            metadata={"engine": "error", "fallback_reason": type(exc).__name__},
        )
        _command_registry.complete(session_id=payload.session_id, command_id=command_id, outcome=failed)
        return _response_from_outcome(failed, command_id=command_id)
    finally:
        _command_admission.release()


@app.get("/memory", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def export_memory(limit: Optional[int] = None, offset: int = 0, session_id: str = "default"):
    """Export only the requested local session's memory."""
    return memory_store.export(limit=limit, offset=offset, session_id=session_id)


@app.delete("/memory", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def clear_memory(session_id: str = "default"):
    """Clear only the requested local session's memory."""
    memory_store.clear(session_id=session_id)
    with _state_lock:
        CONVERSATION_HISTORY.pop(session_id, None)
    return {"status": "memory_cleared"}


def _fact_payload(fact) -> dict:
    return {
        "key": fact.key,
        "value": fact.value,
        "provenance": fact.provenance,
        "confidence": fact.confidence,
        "created_at": fact.created_at,
        "updated_at": fact.updated_at,
    }


@app.get("/facts", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def list_facts(session_id: str = "default", limit: int = 100):
    try:
        return {"facts": [_fact_payload(fact) for fact in _fact_store.list(session_id=session_id, limit=limit)]}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/facts", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def upsert_fact(payload: FactUpsertRequest):
    try:
        fact = _fact_store.upsert(
            session_id=payload.session_id,
            key=payload.key,
            value=payload.value,
            provenance=payload.provenance,
            confidence=payload.confidence,
        )
        return _fact_payload(fact)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/facts/{key}", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def forget_fact(key: str, session_id: str = "default"):
    try:
        if not _fact_store.delete(session_id=session_id, key=key):
            raise HTTPException(status_code=404, detail="Fact not found")
        return {"status": "forgotten", "key": key}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/knowledge/search", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def search_local_documents(query: str, limit: int = 3):
    if not query.strip() or len(query) > 1_000:
        raise HTTPException(status_code=400, detail="query must contain between 1 and 1000 characters")
    results = _document_retriever.search(query, limit=limit)
    return {
        "results": [
            {"source": result.source, "excerpt": result.excerpt, "score": result.score}
            for result in results
        ],
        "response": (
            "No matching local documents were found."
            if not results
            else "\n".join(f"[{result.source}] {result.excerpt}" for result in results)
        ),
    }

def _task_payload(task) -> dict:
    return {
        "task_id": task.task_id,
        "session_id": task.session_id,
        "command_id": task.command_id,
        "status": task.status,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "steps": [
            {
                "position": step.position,
                "tool": step.tool_name,
                "status": step.status,
                "result": step.result,
            }
            for step in task.steps
        ],
    }


def _execute_task_runtime(task_id: str | None, payload: TaskStartRequest | TaskResumeRequest, request: Request):
    actions = Actions(ResponseCollector())
    if task_id is None:
        execution = _task_runtime.start(
            [{"tool": step.tool, "args": step.args} for step in payload.steps],
            session_id=payload.session_id,
            command_id=payload.command_id,
            actions=actions,
            client_is_local=_is_local_request(request),
        )
    else:
        execution = _task_runtime.resume(
            task_id,
            session_id=payload.session_id,
            actions=actions,
            client_is_local=_is_local_request(request),
        )
    return {**_task_payload(execution.task), "result": execution.result.status.value, "response": execution.result.spoken}


@app.post("/tasks", dependencies=[Depends(distributed_rate_limit), Depends(require_local_request), Depends(require_api_key)])
async def start_task(payload: TaskStartRequest, request: Request):
    if not _command_admission.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Command queue is full")
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_command_executor, lambda: _execute_task_runtime(None, payload, request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _command_admission.release()


@app.get("/tasks", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def list_tasks(session_id: str = "default", limit: int = 25):
    return {"tasks": [_task_payload(task) for task in _task_runtime.store.list(session_id=session_id, limit=limit)]}


@app.get("/tasks/{task_id}", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def get_task(task_id: str, session_id: str = "default"):
    task = _task_runtime.store.get(task_id, session_id=session_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return _task_payload(task)


@app.post("/tasks/{task_id}/resume", dependencies=[Depends(distributed_rate_limit), Depends(require_local_request), Depends(require_api_key)])
async def resume_task(task_id: str, payload: TaskResumeRequest, request: Request):
    if not _command_admission.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Command queue is full")
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_command_executor, lambda: _execute_task_runtime(task_id, payload, request))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    finally:
        _command_admission.release()

def _evidence_payload(evidence) -> dict:
    """Return attributable evidence without exposing local artifact paths."""
    return {
        "evidence_id": evidence.evidence_id,
        "kind": evidence.kind,
        "session_id": evidence.session_id,
        "task_id": evidence.task_id,
        "status": evidence.status,
        "created_at": evidence.created_at,
        "sha256": evidence.sha256,
        "metadata": evidence.metadata,
    }


def _draft_payload(draft) -> dict:
    return {
        "draft_id": draft.draft_id,
        "kind": draft.kind,
        "session_id": draft.session_id,
        "task_id": draft.task_id,
        "status": draft.status,
        "payload": draft.payload,
        "created_at": draft.created_at,
        "delivery": "preview_only",
    }


def _ensure_task_scope(session_id: str, task_id: str | None) -> None:
    if task_id and _task_runtime.store.get(task_id, session_id=session_id) is None:
        raise HTTPException(status_code=404, detail="Task not found")


def _require_local_desktop_feature(enabled: bool, feature_name: str) -> None:
    if not enabled:
        raise HTTPException(status_code=403, detail=f"{feature_name} is disabled")
    if not getattr(config, "LOCAL_DESKTOP_MODE", False) or getattr(config, "WEB_SAFE_MODE", True):
        raise HTTPException(status_code=403, detail=f"{feature_name} requires local desktop mode")


def _issue_scoped_approval(scope: str, subject: str, payload: ScopedApprovalRequest, request: Request) -> dict:
    _ensure_task_scope(payload.session_id, payload.task_id)
    approval = _scoped_approvals.issue(
        scope=scope,
        subject=subject,
        session_id=payload.session_id,
        client_identity=_client_host(request),
        task_id=payload.task_id,
    )
    return {"approval_token": approval.token, "expires_in_seconds": _scoped_approvals.ttl_seconds}


def _consume_scoped_approval(scope: str, subject: str, payload: ScopedApprovalTokenRequest, request: Request) -> None:
    approval = _scoped_approvals.consume(
        payload.approval_token,
        scope=scope,
        subject=subject,
        session_id=payload.session_id,
        client_identity=_client_host(request),
        task_id=payload.task_id,
    )
    if approval is None:
        raise HTTPException(status_code=403, detail="Approval is invalid, expired, or does not match this request")


@app.get("/perception/status", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def perception_status():
    return {
        "enabled": bool(getattr(config, "PERCEPTION_ENABLED", False)),
        "ocr_available": _perception_service.ocr_fn is not None or _optional_module_available("pytesseract"),
        "accessibility_available": _perception_service.accessibility_fn is not None or _optional_module_available("uiautomation"),
        "approval_required": True,
    }


def _optional_module_available(module_name: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(module_name) is not None


@app.post("/perception/screen-captures/approval", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def approve_screen_capture(payload: ScopedApprovalRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "PERCEPTION_ENABLED", False), "Local perception")
    return _issue_scoped_approval("screen_capture", "full_screen", payload, request)


@app.post("/perception/screen-captures", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def capture_screen(payload: ScopedApprovalTokenRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "PERCEPTION_ENABLED", False), "Local perception")
    _consume_scoped_approval("screen_capture", "full_screen", payload, request)
    try:
        evidence = _perception_service.capture_screen(
            session_id=payload.session_id,
            task_id=payload.task_id,
            client_identity=_client_host(request),
        )
    except PerceptionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _evidence_payload(evidence)


@app.post("/perception/screen-captures/{evidence_id}/ocr", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def ocr_screen_capture(evidence_id: str, payload: OCRRequest):
    _require_local_desktop_feature(getattr(config, "PERCEPTION_ENABLED", False), "Local perception")
    evidence = _evidence_store.get(evidence_id, session_id=payload.session_id)
    if evidence is None:
        raise HTTPException(status_code=404, detail="Screen capture not found")
    try:
        return {"evidence": _evidence_payload(evidence), "text": _perception_service.extract_ocr(evidence)}
    except (PerceptionUnavailable, FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/perception/accessibility/approval", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def approve_accessibility_snapshot(payload: ScopedApprovalRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "PERCEPTION_ENABLED", False), "Local perception")
    return _issue_scoped_approval("accessibility_snapshot", "foreground_window", payload, request)


@app.post("/perception/accessibility", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def capture_accessibility_snapshot(payload: ScopedApprovalTokenRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "PERCEPTION_ENABLED", False), "Local perception")
    _consume_scoped_approval("accessibility_snapshot", "foreground_window", payload, request)
    try:
        evidence, snapshot = _perception_service.accessibility_snapshot(
            session_id=payload.session_id,
            task_id=payload.task_id,
            client_identity=_client_host(request),
        )
    except PerceptionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"evidence": _evidence_payload(evidence), "snapshot": snapshot}


@app.get("/perception/evidence", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def list_perception_evidence(session_id: str = "default", limit: int = 50):
    return {"evidence": [_evidence_payload(item) for item in _evidence_store.list(session_id=session_id, limit=limit)]}


@app.post("/browser-workflows/approval", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def approve_browser_workflow(payload: BrowserWorkflowApprovalRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "BROWSER_WORKFLOWS_ENABLED", False), "Browser workflows")
    try:
        subject = _browser_workflows.normalize_url(payload.url)
    except BrowserWorkflowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _issue_scoped_approval("browser_navigation", subject, payload, request)


@app.post("/browser-workflows/open", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def open_browser_workflow(payload: BrowserWorkflowOpenRequest, request: Request):
    _require_local_desktop_feature(getattr(config, "BROWSER_WORKFLOWS_ENABLED", False), "Browser workflows")
    try:
        subject = _browser_workflows.normalize_url(payload.url)
    except BrowserWorkflowValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _consume_scoped_approval("browser_navigation", subject, payload, request)
    try:
        evidence = _browser_workflows.open_approved_url(
            subject,
            session_id=payload.session_id,
            task_id=payload.task_id,
            client_identity=_client_host(request),
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Browser workflow failed") from exc
    return _evidence_payload(evidence)


def _require_integration_scope(scope: str) -> None:
    if not getattr(config, "INTEGRATIONS_ENABLED", False) or scope not in getattr(config, "INTEGRATION_ALLOWED_SCOPES", ()):
        raise HTTPException(status_code=403, detail="That local integration preview is disabled")


@app.post("/integrations/calendar/previews", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def create_calendar_preview(payload: CalendarPreviewRequest, request: Request):
    _require_integration_scope("calendar_preview")
    _ensure_task_scope(payload.session_id, payload.task_id)
    try:
        starts_at = datetime.fromisoformat(payload.starts_at)
        ends_at = datetime.fromisoformat(payload.ends_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Calendar preview times must be ISO-8601 values") from exc
    if ends_at <= starts_at:
        raise HTTPException(status_code=400, detail="Calendar preview must end after it starts")
    draft = _integration_drafts.create(
        kind="calendar_preview",
        session_id=payload.session_id,
        task_id=payload.task_id,
        client_identity=_client_host(request),
        payload={"title": payload.title, "starts_at": payload.starts_at, "ends_at": payload.ends_at, "notes": payload.notes},
    )
    return _draft_payload(draft)


@app.post("/integrations/mail/drafts", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def create_mail_draft(payload: MailDraftRequest, request: Request):
    _require_integration_scope("mail_draft")
    _ensure_task_scope(payload.session_id, payload.task_id)
    if "@" not in payload.recipient or payload.recipient.startswith("@") or payload.recipient.endswith("@"):
        raise HTTPException(status_code=400, detail="Mail draft recipient must be an email address")
    draft = _integration_drafts.create(
        kind="mail_draft",
        session_id=payload.session_id,
        task_id=payload.task_id,
        client_identity=_client_host(request),
        payload={"recipient": payload.recipient, "subject": payload.subject, "body": payload.body},
    )
    return _draft_payload(draft)


@app.get("/integrations/drafts", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def list_integration_drafts(session_id: str = "default", limit: int = 50):
    return {"drafts": [_draft_payload(draft) for draft in _integration_drafts.list(session_id=session_id, limit=limit)]}


@app.delete("/integrations/drafts/{draft_id}", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def delete_integration_draft(draft_id: str, session_id: str = "default"):
    if not _integration_drafts.delete(draft_id, session_id=session_id):
        raise HTTPException(status_code=404, detail="Integration draft not found")
    return {"status": "deleted", "draft_id": draft_id}

async def _read_voice_upload(audio: UploadFile, request: Request | None = None) -> bytes:
    """Read a multipart audio upload with an explicit bounded byte budget."""
    limit = getattr(config, "VOICE_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
    if request is not None:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > limit + 65_536:
            raise AudioValidationError("Audio upload exceeds the configured size limit")
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await audio.read(min(64 * 1024, limit - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise AudioValidationError("Audio upload exceeds the configured size limit")
        chunks.append(chunk)
    return b"".join(chunks)


async def _run_voice_work(operation):
    if not _voice_admission.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Local voice queue is full")
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_voice_executor, operation)
    finally:
        _voice_admission.release()


def _voice_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AudioValidationError) or isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, (STTUnavailableError, TTSUnavailableError)):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail="Local voice processing failed")


@app.post(
    "/voice/transcribe",
    response_model=TranscriptionResponse,
    dependencies=[Depends(require_local_request), Depends(require_api_key)],
)
async def transcribe_voice(request: Request, audio: UploadFile = File(...)):
    try:
        audio_bytes = await _read_voice_upload(audio, request)
        transcript = await _run_voice_work(lambda: voice_pipeline.transcribe(audio_bytes))
        return TranscriptionResponse(transcript=transcript, provider=voice_pipeline.stt.provider)
    except Exception as exc:
        raise _voice_http_error(exc) from exc


@app.post(
    "/voice/wake-word",
    dependencies=[Depends(require_local_request), Depends(require_api_key)],
)
async def detect_local_wake_word(request: Request, audio: UploadFile = File(...)):
    try:
        audio_bytes = await _read_voice_upload(audio, request)
        detection = await _run_voice_work(lambda: local_wake_detector.detect(audio_bytes))
        return {"detected": detection.detected, "provider": detection.provider}
    except Exception as exc:
        raise _voice_http_error(exc) from exc


@app.post(
    "/voice-turns/{command_id}/cancel",
    dependencies=[Depends(require_local_request), Depends(require_api_key)],
)
async def cancel_voice_turn(command_id: str, payload: VoiceTurnCancelRequest, request: Request):
    if not _voice_turns.cancel(
        command_id=command_id,
        session_id=payload.session_id,
        client_identity=_client_host(request),
    ):
        raise HTTPException(status_code=404, detail="Active voice turn not found")
    return {"status": "cancelled", "command_id": command_id}


@app.post(
    "/voice/synthesize",
    dependencies=[Depends(require_local_request), Depends(require_api_key)],
)
async def synthesize_voice(payload: SynthesisRequest):
    try:
        audio = await _run_voice_work(lambda: voice_pipeline.synthesize(payload.text))
        return Response(content=audio, media_type="audio/wav")
    except Exception as exc:
        raise _voice_http_error(exc) from exc


@app.post(
    "/voice/synthesize/stream",
    dependencies=[Depends(require_local_request), Depends(require_api_key)],
)
def synthesize_voice_stream(payload: SynthesisStreamRequest):
    def event_generator():
        try:
            tts = getattr(voice_pipeline, "tts", None)
            if tts and hasattr(tts, "synthesize_stream"):
                for idx, total, chunk_audio, prov in tts.synthesize_stream(
                    payload.text, fast_ack=payload.fast_ack
                ):
                    b64 = base64.b64encode(chunk_audio).decode("ascii")
                    yield json.dumps({
                        "type": "audio_chunk",
                        "index": idx,
                        "total": total,
                        "audio_base64": b64,
                        "mime_type": "audio/wav",
                        "provider": prov,
                    }) + "\n"
            else:
                audio = voice_pipeline.synthesize(payload.text)
                b64 = base64.b64encode(audio).decode("ascii")
                yield json.dumps({
                    "type": "audio_chunk",
                    "index": 0,
                    "total": 1,
                    "audio_base64": b64,
                    "mime_type": "audio/wav",
                    "provider": getattr(voice_pipeline.tts, "provider", "unknown"),
                }) + "\n"
            yield json.dumps({"type": "done"}) + "\n"
        except Exception as exc:
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(event_generator(), media_type="application/x-ndjson")


@app.post(
    "/voice-command",
    response_model=VoiceCommandResponse,
    dependencies=[
        Depends(distributed_rate_limit),
        Depends(require_local_request),
        Depends(require_api_key),
    ],
)
async def process_voice_command(
    http_request: Request,
    audio: UploadFile = File(...),
    approval_token: Optional[str] = Form(None),
    session_id: str = Form("default"),
    command_id: Optional[str] = Form(None),
    synthesize: bool = Form(True),
):
    resolved_command_id = command_id or uuid.uuid4().hex
    client_identity = _client_host(http_request)
    existing = _command_registry.reserve(session_id=session_id, command_id=resolved_command_id)
    if existing is not None:
        return VoiceCommandResponse(
            transcript="",
            response=existing.response,
            action_status=existing.action_status,
            sentiment=existing.sentiment,
            command_id=resolved_command_id,
            metadata=existing.metadata,
        )

    approval = None
    if approval_token:
        approval = _approval_store.consume(
            approval_token, session_id=session_id, client_identity=client_identity
        )
        if approval is None:
            _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
            return VoiceCommandResponse(
                transcript="",
                response="That approval is invalid, expired, or has already been used.",
                action_status="denied",
                sentiment="negative",
                command_id=resolved_command_id,
                metadata={"engine": "approval", "fallback_reason": "invalid_approval"},
            )
    if not _command_admission.acquire(blocking=False):
        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        return VoiceCommandResponse(
            transcript="",
            response="The command queue is full. Please try again shortly.",
            action_status="failed",
            sentiment="negative",
            command_id=resolved_command_id,
            metadata={"engine": "command_admission", "fallback_reason": "queue_full"},
        )
    turn = _voice_turns.start(
        command_id=resolved_command_id,
        session_id=session_id,
        client_identity=client_identity,
    )
    turn_failed = False
    try:
        with _state_lock:
            history_snapshot = list(CONVERSATION_HISTORY.get(session_id, []))
        audio_bytes = await _read_voice_upload(audio, http_request)
        result = await _run_voice_work(lambda: voice_pipeline.execute(
            audio_bytes,
            execute_command,
            synthesize=synthesize,
            confirm=approval is not None,
            pending_command=approval.command if approval else None,
            command_id=resolved_command_id,
            session_id=session_id,
            brain=brain,
            llm=llm,
            conversation_history=history_snapshot,
            memory_summary_fn=lambda: _memory_summary(session_id),
            knowledge_context_fn=_knowledge_context,
            append_conversation_fn=lambda query, response: _append_conversation(
                query, response, session_id=session_id
            ),
            analyze_sentiment_fn=analyze_sentiment,
            client_is_local=_is_local_request(http_request),
            cancellation_token=turn.cancellation,
        ))
        issued_token = None
        if result.outcome.action_status == "confirmation_required":
            issued_token = _approval_store.issue(
                command=result.transcript,
                session_id=session_id,
                client_identity=client_identity,
            ).token
            result.outcome.pending_command = None
            _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        else:
            _command_registry.complete(
                session_id=session_id, command_id=resolved_command_id, outcome=result.outcome
            )
        audio_base64 = base64.b64encode(result.audio).decode("ascii") if result.audio else None
        return VoiceCommandResponse(
            transcript=result.transcript,
            response=result.outcome.response,
            action_status=result.outcome.action_status,
            sentiment=result.outcome.sentiment,
            command_id=resolved_command_id,
            approval_token=issued_token,
            metadata=result.outcome.metadata,
            audio_base64=audio_base64,
            audio_mime_type="audio/wav" if audio_base64 else None,
        )
    except Exception as exc:
        turn_failed = True
        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        raise _voice_http_error(exc) from exc
    finally:
        _voice_turns.finish(turn, failed=turn_failed)
        _command_admission.release()


@app.post(
    "/voice-command/stream",
    dependencies=[
        Depends(distributed_rate_limit),
        Depends(require_local_request),
        Depends(require_api_key),
    ],
)
async def process_voice_command_stream(
    http_request: Request,
    audio: UploadFile = File(...),
    approval_token: Optional[str] = Form(None),
    session_id: str = Form("default"),
    command_id: Optional[str] = Form(None),
    synthesize: bool = Form(True),
    audio_mode: str = Form("chunked"),
    fast_ack: bool = Form(False),
):
    resolved_command_id = command_id or uuid.uuid4().hex
    client_identity = _client_host(http_request)
    existing = _command_registry.reserve(session_id=session_id, command_id=resolved_command_id)
    if existing is not None:
        def cached_event_generator():
            yield json.dumps({
                "type": "text_final",
                "response": existing.response,
                "action_status": existing.action_status,
                "sentiment": existing.sentiment,
                "command_id": resolved_command_id,
                "metadata": existing.metadata,
            }) + "\n"
            yield json.dumps({"type": "done"}) + "\n"
        return StreamingResponse(cached_event_generator(), media_type="application/x-ndjson")

    approval = None
    if approval_token:
        approval = _approval_store.consume(
            approval_token, session_id=session_id, client_identity=client_identity
        )
        if approval is None:
            _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
            def denied_event_generator():
                yield json.dumps({
                    "type": "text_final",
                    "response": "That approval is invalid, expired, or has already been used.",
                    "action_status": "denied",
                    "command_id": resolved_command_id,
                    "metadata": {"engine": "approval", "fallback_reason": "invalid_approval"},
                }) + "\n"
                yield json.dumps({"type": "done"}) + "\n"
            return StreamingResponse(denied_event_generator(), media_type="application/x-ndjson")
    if not _command_admission.acquire(blocking=False):
        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        raise HTTPException(status_code=503, detail="Command queue is full")

    if not _voice_admission.acquire(blocking=False):
        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        _command_admission.release()
        raise HTTPException(status_code=503, detail="Local voice queue is full")

    turn = _voice_turns.start(
        command_id=resolved_command_id,
        session_id=session_id,
        client_identity=client_identity,
    )
    try:
        with _state_lock:
            history_snapshot = list(CONVERSATION_HISTORY.get(session_id, []))
        audio_bytes = await _read_voice_upload(audio, http_request)
    except Exception as exc:
        _voice_turns.finish(turn, failed=True)
        _voice_admission.release()
        _command_admission.release()
        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
        raise _voice_http_error(exc) from exc
    is_local = _is_local_request(http_request)

    def event_generator():
        completed = False
        failed = False
        try:
            for event in execute_conversational_stream(
                voice_pipeline,
                audio_bytes,
                execute_command,
                synthesize=synthesize,
                audio_mode=audio_mode,
                fast_ack=fast_ack,
                confirm=approval is not None,
                pending_command=approval.command if approval else None,
                command_id=resolved_command_id,
                session_id=session_id,
                brain=brain,
                llm=llm,
                conversation_history=history_snapshot,
                memory_summary_fn=lambda: _memory_summary(session_id),
                knowledge_context_fn=_knowledge_context,
                append_conversation_fn=lambda query, response: _append_conversation(
                    query, response, session_id=session_id
                ),
                analyze_sentiment_fn=analyze_sentiment,
                client_is_local=is_local,
                cancellation_token=turn.cancellation,
            ):
                if event.get("type") == "text_final":
                    event["command_id"] = resolved_command_id
                    if event.get("action_status") == "confirmation_required":
                        event["approval_token"] = _approval_store.issue(
                            command=event.get("transcript", ""),
                            session_id=session_id,
                            client_identity=client_identity,
                        ).token
                        event.pop("pending_command", None)
                        _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
                    else:
                        _command_registry.complete(
                            session_id=session_id,
                            command_id=resolved_command_id,
                            outcome=CommandOutcome(
                                response=event.get("response", ""),
                                action_status=event.get("action_status", "failed"),
                                sentiment=event.get("sentiment", "neutral"),
                                metadata=event.get("metadata", {}),
                            ),
                        )
                    completed = True
                yield json.dumps(event) + "\n"
        except GeneratorExit:
            turn.cancel()
            raise
        except Exception:
            failed = True
            logger.exception("Error in voice-command stream")
            yield json.dumps({"type": "error", "message": "Local voice processing failed"}) + "\n"
        finally:
            if not completed:
                _command_registry.abandon(session_id=session_id, command_id=resolved_command_id)
            _voice_turns.finish(turn, failed=failed)
            _voice_admission.release()
            _command_admission.release()

    return StreamingResponse(event_generator(), media_type="application/x-ndjson")

@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/model/status", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def model_status():
    """Return the status of the local models for UI lazy-loading and management."""
    status_str = "ready" if _llm_status["ready"] else ("missing" if _llm_status["missing"] else ("loading" if _llm_status["loading"] else "error"))
    tts_readiness = voice_pipeline.tts.readiness_status() if hasattr(voice_pipeline, "tts") and hasattr(voice_pipeline.tts, "readiness_status") else {}
    voice_status = voice_pipeline.status()
    voice_status["wake_word"] = local_wake_detector.status()
    return {
        "neural_net": {
            "enabled": getattr(config, "USE_NEURAL_NET", True),
            "loaded": brain is not None,
            "name": os.path.basename(getattr(config, "NEURAL_NET_MODEL_PATH", "models/chat_model.h5"))
        },
        "gguf_llm": {
            "enabled": getattr(config, "USE_LLM", True),
            "loaded": _llm_status["ready"],
            "status": status_str,
            "message": _llm_status["message"],
            "name": os.path.basename(MODEL_PATH)
        },
        "voice": voice_status,
        "tts": tts_readiness,
    }


def _debug_health():
    with _state_lock:
        history_len = len(CONVERSATION_HISTORY)
    return {
        "status": "ok",
        "use_neural_net": getattr(config, "USE_NEURAL_NET", True),
        "neural_net_loaded": brain is not None,
        "use_llm": getattr(config, "USE_LLM", True),
        "llm_loaded": llm is not None,

        "local_desktop_mode": getattr(config, "LOCAL_DESKTOP_MODE", False),
        "web_safe_mode": getattr(config, "WEB_SAFE_MODE", True),
        "conversation_history_len": history_len,
        "memory_summary_chars": len(_memory_summary()),
    }


@app.get("/debug/health", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def debug_health():
    return _debug_health()


def _settings_path() -> str:
    return os.path.abspath(os.path.join(config.DATA_DIR, "settings.json"))


@app.get("/settings", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def get_settings():
    settings_path = _settings_path()
    try:
        if not os.path.exists(settings_path):
            return {}
        import json
        with open(settings_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        logger.exception("Failed to read settings")
        raise HTTPException(status_code=500, detail="Failed to read settings")


@app.post("/settings", dependencies=[Depends(require_local_request), Depends(require_api_key)])
def update_settings(payload: SettingsPayload):
    settings_path = _settings_path()
    tmp_path = f"{settings_path}.tmp"
    try:
        import json
        data = payload.model_dump(exclude_none=True)
        existing = {}
        if os.path.exists(settings_path):
            try:
                with open(settings_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                logger.warning("Could not parse existing settings.json, overwriting with new settings")
        existing.update(data)
        os.makedirs(os.path.dirname(settings_path), exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2)
        os.replace(tmp_path, settings_path)
        return {"status": "ok"}

    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            logger.exception("Failed to clean up temporary settings file")
        logger.exception("Failed to write settings")
        raise HTTPException(status_code=500, detail="Failed to write settings")


if getattr(config, "SERVE_FRONTEND", False) and os.path.isdir(getattr(config, "FRONTEND_DIST_DIR", "")):
    app.mount("/ui", StaticFiles(directory=config.FRONTEND_DIST_DIR, html=True), name="local-ui")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
