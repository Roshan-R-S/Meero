import json
import os
import shutil
import sys
from urllib.parse import urlsplit

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_ORIGINAL_ENV_KEYS = set(os.environ)


def _load_env_file(path, override_loaded=False):
    if not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8") as env_file:
        for raw_line in env_file:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("\"'")
            if not key:
                continue
            # Explicit process environment variables always take precedence over
            # .env files; `override_loaded=True` lets backend/.env replace
            # values loaded from earlier .env files (e.g. root .env).
            if key in _ORIGINAL_ENV_KEYS:
                continue
            if override_loaded or key not in os.environ:
                os.environ[key] = value


if getattr(sys, "frozen", False):
    _load_env_file(os.path.join(os.path.dirname(sys.executable), ".env"))
_load_env_file(os.path.join(BASE_DIR, ".env"))
_load_env_file(os.path.join(BASE_DIR, "backend", ".env"), override_loaded=True)


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name, default):
    value = os.environ.get(name)
    if not value:
        return default
    return [item.strip() for item in value.split(",") if item.strip()]


# Assistant Settings
ASSISTANT_NAME = "Meero"
USER_NAME = os.environ.get("MEERO_USER_NAME", "User")


# Paths
# Source checkouts keep state in the repository data directory. Frozen desktop
# packages use a per-user writable directory unless MEERO_DATA_DIR overrides it.
def _resolve_data_dir() -> str:
    configured = os.environ.get("MEERO_DATA_DIR")
    if configured:
        resolved = os.path.abspath(os.path.expanduser(configured))
    elif getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        resolved = os.path.join(local_app_data, "Meero", "data")
    else:
        resolved = os.path.join(BASE_DIR, "data")
    os.makedirs(resolved, exist_ok=True)
    return resolved


DATA_DIR = _resolve_data_dir()
INTENTS_FILE = os.path.join(DATA_DIR, "intents.json")
if not os.path.isfile(INTENTS_FILE):
    INTENTS_FILE = os.path.join(BASE_DIR, "data", "intents.json")


def _resolve_frontend_dist_dir() -> str:
    configured = os.environ.get("MEERO_FRONTEND_DIST_DIR")
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    package_root = getattr(sys, "_MEIPASS", BASE_DIR) if getattr(sys, "frozen", False) else BASE_DIR
    return os.path.join(package_root, "frontend", "dist")


FRONTEND_DIST_DIR = _resolve_frontend_dist_dir()
SERVE_FRONTEND = _env_bool("SERVE_FRONTEND", bool(getattr(sys, "frozen", False)))
# Default model locations live under the `models/` directory. The training
# script will write versioned artifacts and also update the canonical
# filenames below so the app always loads the latest model by default.
MODEL_DIR = os.path.abspath(
    os.environ.get("MEERO_MODEL_DIR")
    or os.path.join(
        os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else BASE_DIR, "models"
    )
)
os.makedirs(MODEL_DIR, exist_ok=True)
LOCAL_LLM_DIR = os.path.join(MODEL_DIR, "local-llm")
LOCAL_STT_DIR = os.path.join(MODEL_DIR, "local-stt")
LOCAL_TTS_DIR = os.path.join(MODEL_DIR, "local-tts")
NEURAL_BACKEND = os.environ.get("MEERO_NEURAL_BACKEND", "keras")
MODEL_FILE = os.path.join(
    MODEL_DIR, "chat_model.onnx" if NEURAL_BACKEND == "onnx" else "chat_model.h5"
)
TOKENIZER_FILE = os.path.join(MODEL_DIR, "tokenizer.json")
LABEL_ENCODER_FILE = os.path.join(MODEL_DIR, "label_encoder.json")


# Apps — resolved dynamically so paths work on any Windows install
CALCULATOR_PATH = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "calc.exe")
NOTEPAD_PATH = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "notepad.exe")
PAINT_PATH = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "mspaint.exe")
if not os.path.isfile(PAINT_PATH) and os.environ.get("LOCALAPPDATA"):
    PAINT_PATH = os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "WindowsApps", "mspaint.exe")
VSCODE_PATH = shutil.which("code") or "C:\\Windows\\System32\\code.exe"

# Social Media URLs
SOCIAL_MEDIA_URLS = {
    "facebook": "https://www.facebook.com/",
    "whatsapp": "https://web.whatsapp.com/",
    "discord": "https://discord.com/",
    "instagram": "https://www.instagram.com/",
    "youtube": "https://www.youtube.com/",
}

# University Schedule (loaded from data/schedule.json)
_schedule_path = os.path.join(BASE_DIR, "data", "schedule.json")
try:
    with open(_schedule_path, "r", encoding="utf-8") as _f:
        SCHEDULE = json.load(_f)
except (FileNotFoundError, json.JSONDecodeError):
    SCHEDULE = {}

# LLM Configuration
DEFAULT_LOCAL_LLM_MODEL_FILE = "Llama-3.2-1B-Instruct-Q4_K_M.gguf"
DEFAULT_GGUF_TEACHER_MODEL_FILES = [
    "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
    "mistral-7b-instruct-v0.1.Q5_K_M.gguf",
    "Qwen3-4B-Q2_K_L.gguf",
]


def _resolve_local_llm_model_path():
    configured_path = os.environ.get("LOCAL_LLM_MODEL_PATH")
    configured_file = os.environ.get("LOCAL_LLM_MODEL_FILE")
    candidate = configured_path or configured_file or DEFAULT_LOCAL_LLM_MODEL_FILE
    if os.path.isabs(candidate):
        return candidate
    preferred = os.path.join(LOCAL_LLM_DIR, candidate)
    legacy = os.path.join(MODEL_DIR, candidate)
    return preferred if os.path.exists(preferred) or not os.path.exists(legacy) else legacy


LLM_MODEL_PATH = _resolve_local_llm_model_path()
# Optional checksum manifest produced by the Windows release build.
MODEL_RELEASE_MANIFEST_PATH = os.environ.get("MODEL_RELEASE_MANIFEST_PATH", "")


def _resolve_teacher_model_paths():
    resolved = []
    for candidate in DEFAULT_GGUF_TEACHER_MODEL_FILES:
        if os.path.isabs(candidate):
            candidates = [candidate]
        else:
            candidates = [
                os.path.join(LOCAL_LLM_DIR, candidate),
                os.path.join(MODEL_DIR, candidate),
            ]
        existing = next((path for path in candidates if os.path.exists(path)), None)
        if existing:
            resolved.append(existing)
    return resolved


DEFAULT_GGUF_TEACHER_MODEL_PATHS = _resolve_teacher_model_paths()

# Feature flags
# The committed classifier currently remains opt-in until it passes the independent
# release gates. The local GGUF fallback remains available and never leaves the host.
USE_NEURAL_NET = _env_bool(
    "USE_NEURAL_NET",
    all(os.path.isfile(p) for p in (MODEL_FILE, TOKENIZER_FILE, LABEL_ENCODER_FILE)),
)
USE_LLM = _env_bool("USE_LLM", not getattr(sys, "frozen", False) or os.path.isfile(LLM_MODEL_PATH))
AI_FALLBACK_MODE = os.environ.get("AI_FALLBACK_MODE", "full").strip().lower()
MODEL_ENFORCE_MANIFEST = _env_bool("MODEL_ENFORCE_MANIFEST", False)


def _has_nvidia_gpu_driver() -> bool:
    return bool(
        shutil.which("nvidia-smi")
        or (os.name == "nt" and os.path.exists(r"C:\Windows\System32\nvidia-smi.exe"))
    )


LLM_DEVICE = (os.getenv("LLM_DEVICE") or os.getenv("LOCAL_LLM_DEVICE") or "auto").strip().lower()
LLM_BACKEND = os.getenv("LLM_BACKEND", "auto").strip().lower()
LLM_GPU_LAYERS = os.getenv("LLM_GPU_LAYERS", "auto").strip().lower()
LLM_CONTEXT_SIZE = os.getenv("LLM_CONTEXT_SIZE", "2048")
LOCAL_DESKTOP_MODE = _env_bool("LOCAL_DESKTOP_MODE", False)
WEB_SAFE_MODE = _env_bool("WEB_SAFE_MODE", True)
CORS_ORIGINS = _env_list("CORS_ORIGINS", ["http://localhost:5173", "http://127.0.0.1:5173"])
RATE_LIMIT_BACKEND = os.environ.get("RATE_LIMIT_BACKEND", "auto").strip().lower()
RATE_LIMIT_COOLDOWN = float(os.environ.get("RATE_LIMIT_COOLDOWN", "1.0"))
MEERO_API_KEY = os.environ.get("MEERO_API_KEY", "")
AUTH_MODE = os.environ.get("AUTH_MODE", "api_key").strip().lower()
AUTH_PASSWORD_HASH = os.environ.get("AUTH_PASSWORD_HASH", "")
AUTH_SESSION_TTL_SECONDS = float(os.environ.get("AUTH_SESSION_TTL_SECONDS", str(12 * 60 * 60)))
AUTH_SESSION_DB_PATH = os.environ.get(
    "AUTH_SESSION_DB_PATH", os.path.join(DATA_DIR, "auth_sessions.db")
)
AUTH_COOKIE_SECURE = _env_bool("AUTH_COOKIE_SECURE", True)
PUBLIC_URL = os.environ.get("PUBLIC_URL", "")
# API key requirement: False by default for local desktop / test environments.
# In networked or production deployments (see docker-compose.prod.yml), set to True.
REQUIRE_API_KEY = _env_bool("REQUIRE_API_KEY", False)

# In LOCAL_DESKTOP_MODE, reject non-localhost CORS origins at startup to prevent
# remote sites from accessing desktop automation endpoints.
if LOCAL_DESKTOP_MODE:
    _LOCAL_ORIGIN_HOSTS = {"localhost", "127.0.0.1", "::1"}
    for _origin in CORS_ORIGINS:
        _parsed = urlsplit(_origin.strip())
        if _parsed.scheme not in {"http", "https"} or (
            (_parsed.hostname or "").lower() not in _LOCAL_ORIGIN_HOSTS
        ):
            raise RuntimeError(
                f"CORS origin '{_origin}' is not localhost but LOCAL_DESKTOP_MODE=true. "
                "Remove the non-local origin or set LOCAL_DESKTOP_MODE=false."
            )
PROTECT_METRICS = _env_bool("PROTECT_METRICS", False)
APP_LAUNCH_ALLOWLIST = tuple(_env_list("APP_LAUNCH_ALLOWLIST", []))
APP_CLOSE_ALLOWLIST = tuple(_env_list("APP_CLOSE_ALLOWLIST", []))
APP_FORCE_CLOSE_ALLOWLIST = tuple(_env_list("APP_FORCE_CLOSE_ALLOWLIST", []))
ACTIONS_TIMEOUT_SECONDS = float(os.environ.get("ACTIONS_TIMEOUT_SECONDS", "10"))
COMMAND_MAX_IN_FLIGHT = int(os.environ.get("COMMAND_MAX_IN_FLIGHT", "8"))
COMMAND_DEDUP_TTL_SECONDS = float(os.environ.get("COMMAND_DEDUP_TTL_SECONDS", "300"))
COMMAND_DEDUP_MAX_ENTRIES = int(os.environ.get("COMMAND_DEDUP_MAX_ENTRIES", "256"))
APPROVAL_TTL_SECONDS = float(os.environ.get("APPROVAL_TTL_SECONDS", "120"))

# Neural net confidence threshold (0.0 - 1.0) used to decide whether to use the
# neural net's answer or fall back to the LLM. Keep high if you prefer LLMs.
NEURAL_NET_CONFIDENCE_THRESHOLD = 0.8

# Conversation memory limits. Recent turns stay verbatim; older turns are
# compressed into a lightweight summary for LLM fallback context.
MEMORY_MAX_INTERACTIONS = int(os.environ.get("MEMORY_MAX_INTERACTIONS", "20"))
MEMORY_SUMMARY_MAX_CHARS = int(os.environ.get("MEMORY_SUMMARY_MAX_CHARS", "1200"))
MEMORY_CONTEXT_TOKEN_BUDGET = int(os.environ.get("MEMORY_CONTEXT_TOKEN_BUDGET", "300"))
KNOWLEDGE_CONTEXT_TOKEN_BUDGET = int(os.environ.get("KNOWLEDGE_CONTEXT_TOKEN_BUDGET", "450"))
FACT_DB_PATH = os.environ.get("FACT_DB_PATH", os.path.join(DATA_DIR, "facts.db"))
TASK_DB_PATH = os.environ.get("TASK_DB_PATH", os.path.join(DATA_DIR, "tasks.db"))
TASK_MAX_STEPS = int(os.environ.get("TASK_MAX_STEPS", "8"))
TASK_MAX_STEP_ARGUMENT_BYTES = int(os.environ.get("TASK_MAX_STEP_ARGUMENT_BYTES", "8192"))
TASK_MAX_RUNTIME_SECONDS = float(os.environ.get("TASK_MAX_RUNTIME_SECONDS", "30"))
TASK_STEP_LEASE_SECONDS = float(os.environ.get("TASK_STEP_LEASE_SECONDS", "30"))
KNOWLEDGE_DOCUMENT_ROOTS = tuple(
    _env_list("KNOWLEDGE_DOCUMENT_ROOTS", [os.path.join(BASE_DIR, "docs")])
)
KNOWLEDGE_MAX_FILES = int(os.environ.get("KNOWLEDGE_MAX_FILES", "250"))
KNOWLEDGE_MAX_FILE_BYTES = int(os.environ.get("KNOWLEDGE_MAX_FILE_BYTES", str(512 * 1024)))
KNOWLEDGE_MAX_TOTAL_BYTES = int(os.environ.get("KNOWLEDGE_MAX_TOTAL_BYTES", str(25 * 1024 * 1024)))
KNOWLEDGE_CHUNK_CHARS = int(os.environ.get("KNOWLEDGE_CHUNK_CHARS", "2400"))
KNOWLEDGE_INDEX_DB_PATH = os.environ.get(
    "KNOWLEDGE_INDEX_DB_PATH", os.path.join(DATA_DIR, "document_index.db")
)
KNOWLEDGE_RESULT_CHAR_BUDGET = int(os.environ.get("KNOWLEDGE_RESULT_CHAR_BUDGET", "1800"))
# Explicit local perception. Screen capture and accessibility snapshots are
# disabled until the desktop owner enables them and confirms each request.
PERCEPTION_ENABLED = _env_bool("PERCEPTION_ENABLED", False)
PERCEPTION_APPROVAL_TTL_SECONDS = float(os.environ.get("PERCEPTION_APPROVAL_TTL_SECONDS", "60"))
PERCEPTION_DB_PATH = os.environ.get("PERCEPTION_DB_PATH", os.path.join(DATA_DIR, "perception.db"))
PERCEPTION_SCREENSHOT_DIR = os.environ.get(
    "PERCEPTION_SCREENSHOT_DIR", os.path.join(DATA_DIR, "screenshots")
)
PERCEPTION_MAX_IMAGE_BYTES = int(
    os.environ.get("PERCEPTION_MAX_IMAGE_BYTES", str(10 * 1024 * 1024))
)
PERCEPTION_MAX_OCR_CHARS = int(os.environ.get("PERCEPTION_MAX_OCR_CHARS", "4000"))
PERCEPTION_ACCESSIBILITY_MAX_NODES = int(
    os.environ.get("PERCEPTION_ACCESSIBILITY_MAX_NODES", "100")
)

# External-content workflows stay narrow and disabled by default. Only an
# explicitly allowlisted HTTPS origin may be opened after server-side approval.
BROWSER_WORKFLOWS_ENABLED = _env_bool("BROWSER_WORKFLOWS_ENABLED", False)
BROWSER_WORKFLOW_ALLOWED_ORIGINS = tuple(_env_list("BROWSER_WORKFLOW_ALLOWED_ORIGINS", []))

# Calendar and mail are local previews only. No provider token or send/create
# operation is implemented without a separately enrolled adapter.
INTEGRATIONS_ENABLED = _env_bool("INTEGRATIONS_ENABLED", False)
INTEGRATION_ALLOWED_SCOPES = tuple(_env_list("INTEGRATION_ALLOWED_SCOPES", []))
INTEGRATION_DRAFTS_DB_PATH = os.environ.get(
    "INTEGRATION_DRAFTS_DB_PATH", os.path.join(DATA_DIR, "integration_drafts.db")
)
INTEGRATION_DRAFT_MAX_BYTES = int(os.environ.get("INTEGRATION_DRAFT_MAX_BYTES", "16384"))

# Neural Net Hyperparameters (shared between training and inference)
NEURAL_NET_MAXLEN = 20
NEURAL_NET_VOCAB_SIZE = 1000
NEURAL_NET_EMBEDDING_DIM = int(os.environ.get("NEURAL_NET_EMBEDDING_DIM", "32"))
NEURAL_NET_HIDDEN_DIM = int(os.environ.get("NEURAL_NET_HIDDEN_DIM", "64"))

# Debug flag — when True, unhandled exception responses include the error
# detail string.  Keep False in production to avoid leaking internals.
DEBUG_ERRORS = _env_bool("DEBUG_ERRORS", False)

# Rate-limiter resilience — when True (default), a Redis/rate-limiter failure allows
# the request through so local desktop runs without requiring a Redis daemon.
# In production Compose/networked deployments (see docker-compose.prod.yml),
# set RATE_LIMIT_FAIL_OPEN=false to fail closed.
RATE_LIMIT_FAIL_OPEN = _env_bool("RATE_LIMIT_FAIL_OPEN", True)

# Audit privacy — command and response text remain excluded unless explicitly enabled.
AUDIT_LOG_ENABLED = _env_bool("AUDIT_LOG_ENABLED", True)
AUDIT_LOG_PATH = os.environ.get("AUDIT_LOG_PATH", os.path.join(DATA_DIR, "audit.jsonl"))
AUDIT_LOG_COMMAND_TEXT = _env_bool("AUDIT_LOG_COMMAND_TEXT", False)

# Local voice. Models are installed explicitly; application startup never downloads them.
VOICES_DIR = os.path.join(DATA_DIR, "voices")


def _resolve_reference_audios() -> list[str]:
    env_refs = os.environ.get("VOICE_CLONE_REFERENCE_AUDIOS")
    if env_refs:
        paths = [p.strip() for p in env_refs.split(",") if p.strip()]
        return [p if os.path.isabs(p) else os.path.join(BASE_DIR, p) for p in paths]
    defaults = [
        os.path.join(VOICES_DIR, "reference.wav"),
        os.path.join(VOICES_DIR, "reference1.wav"),
    ]
    existing = [p for p in defaults if os.path.exists(p)]
    if existing:
        return existing
    if os.path.isdir(VOICES_DIR):
        wavs = [
            os.path.join(VOICES_DIR, f)
            for f in os.listdir(VOICES_DIR)
            if f.lower().endswith(".wav")
        ]
        if wavs:
            return sorted(wavs)
    return []


VOICE_CLONE_REFERENCE_AUDIOS = _resolve_reference_audios()
VOICE_STT_PROVIDER = os.environ.get("VOICE_STT_PROVIDER", "vosk").strip().lower()
LOCAL_WAKE_WORD_ENABLED = _env_bool("LOCAL_WAKE_WORD_ENABLED", True)
LOCAL_WAKE_PHRASES = tuple(
    phrase.strip().lower()
    for phrase in os.environ.get("LOCAL_WAKE_PHRASES", "hey meero").split(",")
    if phrase.strip()
)
LOCAL_WAKE_CHECK_INTERVAL_MS = int(os.environ.get("LOCAL_WAKE_CHECK_INTERVAL_MS", "1000"))


def _default_tts_provider() -> str:
    """Pick the best TTS provider based on available hardware.

    XTTS produces high-quality voice-cloned audio but is far too slow on CPU
    (5-15 s per sentence).  Only default to it when a CUDA GPU is available.
    """
    explicit = os.environ.get("VOICE_TTS_PROVIDER")
    if explicit:
        return explicit.strip().lower()

    if VOICE_CLONE_REFERENCE_AUDIOS and _has_nvidia_gpu_driver():
        try:
            import torch

            if torch.cuda.is_available():
                return "xtts"
        except Exception:
            pass

    # Fast providers: piper (if model present), else Windows SAPI
    piper_model = os.path.join(LOCAL_TTS_DIR, "voice.onnx")
    if os.path.exists(piper_model) and shutil.which("piper"):
        return "piper"
    if os.name == "nt":
        return "sapi"
    return "piper"


VOICE_TTS_PROVIDER = _default_tts_provider()

VOSK_MODEL_PATH = os.environ.get("VOSK_MODEL_PATH", os.path.join(LOCAL_STT_DIR, "vosk-en-us"))
WHISPER_MODEL_PATH = os.environ.get("WHISPER_MODEL_PATH", os.path.join(LOCAL_STT_DIR, "whisper"))
PIPER_MODEL_PATH = os.environ.get("PIPER_MODEL_PATH", os.path.join(LOCAL_TTS_DIR, "voice.onnx"))
PIPER_EXECUTABLE = os.environ.get("PIPER_EXECUTABLE", "piper")
XTTS_MODEL_DIR = os.environ.get("XTTS_MODEL_DIR", os.path.join(LOCAL_TTS_DIR, "xtts_v2"))
XTTS_LANGUAGE = os.environ.get("XTTS_LANGUAGE", "en").strip().lower()
XTTS_USE_GPU = os.environ.get("XTTS_USE_GPU", "auto").strip().lower()
VOICE_MAX_UPLOAD_BYTES = int(os.environ.get("VOICE_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
VOICE_MAX_DURATION_SECONDS = float(os.environ.get("VOICE_MAX_DURATION_SECONDS", "30"))
VOICE_TTS_TIMEOUT_SECONDS = float(os.environ.get("VOICE_TTS_TIMEOUT_SECONDS", "15"))
DESKTOP_SUBPROCESS_TIMEOUT_SECONDS = float(
    os.environ.get("DESKTOP_SUBPROCESS_TIMEOUT_SECONDS", "5")
)

# Weather API (OpenWeatherMap)
OPENWEATHERMAP_API_KEY = os.environ.get("OPENWEATHERMAP_API_KEY", "").strip()
OPENWEATHERMAP_DEFAULT_CITY = os.environ.get("OPENWEATHERMAP_DEFAULT_CITY", "Chennai").strip()
OPENWEATHERMAP_UNITS = os.environ.get("OPENWEATHERMAP_UNITS", "metric").strip().lower()

# Voice Latency & Streaming Settings
VOICE_LOW_LATENCY_MODE = _env_bool("VOICE_LOW_LATENCY_MODE", True)
VOICE_FAST_ACK_ENABLED = _env_bool("VOICE_FAST_ACK_ENABLED", True)
VOICE_FAST_ACK_PROVIDER = os.environ.get("VOICE_FAST_ACK_PROVIDER", "piper").strip().lower()
VOICE_LLM_MAX_TOKENS = int(os.environ.get("VOICE_LLM_MAX_TOKENS", "96"))
VOICE_STREAM_CHUNK_MIN_CHARS = int(os.environ.get("VOICE_STREAM_CHUNK_MIN_CHARS", "60"))
VOICE_STREAM_CHUNK_MAX_CHARS = int(os.environ.get("VOICE_STREAM_CHUNK_MAX_CHARS", "180"))
VOICE_WORKERS = int(os.environ.get("VOICE_WORKERS", "2"))
VOICE_PROCESS_ISOLATION = _env_bool("VOICE_PROCESS_ISOLATION", True)
VOICE_WORKER_MAX_PAYLOAD_BYTES = int(
    os.environ.get("VOICE_WORKER_MAX_PAYLOAD_BYTES", str(20 * 1024 * 1024))
)
LLM_PROCESS_ISOLATION = _env_bool("LLM_PROCESS_ISOLATION", True)
LLM_STARTUP_TIMEOUT_SECONDS = float(os.environ.get("LLM_STARTUP_TIMEOUT_SECONDS", "180"))
LLM_TIMEOUT_SECONDS = float(os.environ.get("LLM_TIMEOUT_SECONDS", "60"))
VOICE_MAX_IN_FLIGHT = int(os.environ.get("VOICE_MAX_IN_FLIGHT", "4"))
VOICE_TURN_REGISTRY_MAX = int(os.environ.get("VOICE_TURN_REGISTRY_MAX", "128"))
