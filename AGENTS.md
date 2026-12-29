# Agent Guide

Meero is a local-first voice desktop assistant. Preserve its deterministic-first
command pipeline, local safety controls, and private-by-default behavior.

## Working Rules

- Do not add external inference providers.
- Do not weaken local-request, desktop-mode, API-key, allowlist, or confirmation
  checks.
- Treat app launch and close allowlists as fail-closed in local desktop mode.
- Keep spoken command and response text out of audit logs by default.
- Preserve raw user text for memory and local LLM fallback; normalize only for
  deterministic routing.
- Do not commit runtime databases, settings, audit logs, generated model
  reports, caches, or frontend build output.

## Task Entry Points

- Backend APIs, auth, and security: `backend/app.py`, `backend/config_validation.py`
- Command fallback pipeline: `backend/command_service.py`
- Deterministic actions, capabilities, and routing: `core/actions.py`, `core/action_capabilities.py`, `core/actions_routing.py`, `core/tool_registry.py`
- App launch and close safety: `app_launcher.py`
- Browser voice UX: `frontend/src/hooks/useSpeechRecognition.js`,
  `frontend/src/hooks/useSpeechSynthesis.js`
- Model training and evaluation: `scripts/train_and_package.py`,
  `scripts/evaluate.py`
- Deployment and CI: Dockerfiles, Compose files, `.github/workflows/`

See `docs/ARCHITECTURE.md` for the fuller repository and runtime map.

## Validation

```powershell
.\build\ci312-full\Scripts\python.exe verify_changes.py
.\build\ci312-full\Scripts\python.exe -m pytest -q
.\build\ci312-full\Scripts\python.exe -m ruff check .
.\build\ci312-full\Scripts\python.exe -m ruff format --check .
.\build\ci312-full\Scripts\python.exe scripts\secret_scan.py
.\build\ci312-full\Scripts\python.exe scripts\check_artifact_hygiene.py
cd frontend
pnpm exec vitest run
pnpm lint
pnpm run build
pnpm run check:bundle
pnpm exec playwright test --project=chromium
pnpm exec playwright test --project=msedge
pnpm run test:e2e:live
```

Use `requirements-test.txt` for lightweight PR checks and
`requirements-test-full.txt` for AI-backed validation.
