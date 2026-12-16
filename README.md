# Meero

[![CI](https://github.com/Roshan-R-S/Meero/actions/workflows/ci.yml/badge.svg)](https://github.com/Roshan-R-S/Meero/actions/workflows/ci.yml)
[![Playwright E2E](https://github.com/Roshan-R-S/Meero/actions/workflows/playwright.yml/badge.svg)](https://github.com/Roshan-R-S/Meero/actions/workflows/playwright.yml)
[![Model Evaluation](https://github.com/Roshan-R-S/Meero/actions/workflows/eval-on-main.yml/badge.svg)](https://github.com/Roshan-R-S/Meero/actions/workflows/eval-on-main.yml)

Meero is a private, local-first voice desktop assistant. It uses a deterministic command pipeline first, then local neural and GGUF-backed fallbacks when needed. It does not require an external inference provider.

The default configuration is safe for a browser or development environment: desktop automation, screen capture, browser workflows, and integrations are off until explicitly enabled on a trusted local machine.

## What it includes

- Deterministic, local command routing for common assistant and desktop actions.
- Local neural intent classification and optional local GGUF LLM fallback.
- Voice turns with browser microphone input, optional Vosk wake-word/STT, streamed responses, cancellable TTS, and local TTS fallbacks.
- Durable task plans, approved facts, local document retrieval, and bounded context assembly.
- Consent-scoped local screen capture/OCR/accessibility snapshots, a hostname-allowlisted browser workflow, and local-only calendar/email drafts.
- A React + Vite interface, FastAPI API, Windows desktop host, runtime backup/migration, release manifests, and capability checks.

## Requirements

- Windows 10/11 recommended for desktop-assistant features
- Python 3.10 or later (64-bit)
- Node.js 20.19 or later and pnpm
- Optional: local Vosk, Piper, XTTS, and GGUF model files for enhanced voice/LLM features

## Run Meero in development

Run these commands from the repository root in PowerShell. The backend and frontend run in separate terminals.

### 1. Set up Python and configuration

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Review `.env` before starting. For a normal browser/development session, retain the safe defaults:

```env
LOCAL_DESKTOP_MODE=false
WEB_SAFE_MODE=true
```

### 2. Start the backend (terminal 1)

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --reload --host 127.0.0.1 --port 8000
```

The health endpoint is available at <http://127.0.0.1:8000/health>.

### 3. Start the frontend (terminal 2)

```powershell
cd frontend
pnpm install
pnpm run dev
```

Open the URL printed by Vite, normally <http://127.0.0.1:5173>.

## Run as a local desktop assistant

Only use this mode on your own trusted Windows machine. App launch and close operations remain fail-closed until every permitted executable is placed in the corresponding allowlist.

First build the frontend:

```powershell
cd frontend
pnpm install
pnpm run build
cd ..
```

Then set the following values in `.env` as appropriate for your machine:

```env
LOCAL_DESKTOP_MODE=true
WEB_SAFE_MODE=false
APP_LAUNCH_ALLOWLIST=notepad,calculator,paint,vscode,chrome,edge
APP_CLOSE_ALLOWLIST=notepad,calculator,paint,vscode,chrome,edge
APP_FORCE_CLOSE_ALLOWLIST=notepad
```

Start the local desktop host:

```powershell
$env:SERVE_FRONTEND = "true"
.\.venv\Scripts\python.exe -m backend.desktop_main
```

It listens only on `127.0.0.1` and opens <http://127.0.0.1:8000/ui/>. To prevent it from opening a browser window, set `$env:MEERO_DESKTOP_OPEN_BROWSER = "false"` before launching it.

## Optional local capabilities

All optional capabilities are disabled unless you deliberately configure them.

### Models and voice

Configure local model paths in `.env` when you have installed the model files:

```env
LOCAL_LLM_MODEL_PATH=C:\Models\Llama-3.2-1B-Instruct-Q4_K_M.gguf
VOSK_MODEL_PATH=models/local-stt/vosk-en-us
PIPER_MODEL_PATH=models/local-tts/voice.onnx
XTTS_MODEL_DIR=models/local-tts/xtts_v2
```

Without those files, Meero's deterministic features remain available; unavailable local AI or voice providers fail safely. See `scripts/download_models.py` for supported model setup.

### Local perception and browser workflow

Screen capture, OCR, accessibility snapshots, and the narrow browser workflow require all of the following:

- `LOCAL_DESKTOP_MODE=true`
- `WEB_SAFE_MODE=false`
- an explicit feature flag
- a short-lived, server-issued approval token for the exact action

Example feature configuration:

```env
PERCEPTION_ENABLED=true
BROWSER_WORKFLOWS_ENABLED=true
BROWSER_WORKFLOW_ALLOWED_ORIGINS=docs.python.org
```

OCR and accessibility also need their respective local dependencies installed. Evidence is locally attributed to its session, task, and client; raw OCR/accessibility text is not persisted as evidence metadata.

### Calendar and email

Integration endpoints produce local calendar previews and email drafts only. They do not send email, create calendar events, store provider credentials, or contact a remote provider.

```env
INTEGRATIONS_ENABLED=true
INTEGRATION_ALLOWED_SCOPES=calendar_preview,mail_draft
```

## Security model

| Control | Default | Effect |
| --- | --- | --- |
| `WEB_SAFE_MODE` | `true` | Blocks desktop/system automation in web-safe mode. |
| `LOCAL_DESKTOP_MODE` | `false` | Required before trusted local desktop actions can run. |
| App allowlists | empty | Launch, close, and force-close actions fail closed. |
| `REQUIRE_API_KEY` | `false` | Set with `MEERO_API_KEY` for protected local/networked API use. |
| `AUDIT_LOG_COMMAND_TEXT` | `false` | Keeps spoken commands and responses out of audit logs. |
| Scoped approvals | required when enabled | Binds perception/browser actions to the client, session, action, target, and expiry. |

Never expose a development server to an untrusted network. If you enable API protection, choose a unique `MEERO_API_KEY`; do not use the placeholder value in `.env.example`.

## Test and verify

From the repository root:

```powershell
.\.venv\Scripts\python.exe verify_changes.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\secret_scan.py
```

For the frontend:

```powershell
cd frontend
pnpm exec vitest run
pnpm lint
pnpm run build
pnpm exec playwright test
```

## Windows release and upgrades

The Windows release is a PyInstaller one-directory package. It contains the desktop host and built frontend; models, runtime data, captures, audit logs, and secrets remain outside the package.

```powershell
.\.venv\Scripts\python.exe scripts\capability_check.py --strict
.\.venv\Scripts\python.exe scripts\runtime_upgrade.py backup --backup-root $env:LOCALAPPDATA\Meero\backups
```

For a package build, follow [docs/WINDOWS_RELEASE.md](docs/WINDOWS_RELEASE.md). Models should be installed separately and can be verified with a SHA-256 release manifest.

## Repository map

```text
backend/       FastAPI API, voice pipeline, perception, integrations, task runtime
core/          deterministic actions, policy, memory, facts, retrieval, release/runtime tools
frontend/      React + Vite interface and voice hooks
ai/            local neural intent and local LLM support
scripts/       model, validation, release, capability, and upgrade tools
tests/         backend, API, frontend, and release coverage
docs/          architecture and Windows release documentation
```

## Useful commands

```powershell
# Development backend
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --reload --host 127.0.0.1 --port 8000

# Development frontend (run from frontend/)
pnpm run dev

# Local desktop host after frontend build
$env:SERVE_FRONTEND = "true"; .\.venv\Scripts\python.exe -m backend.desktop_main
```
