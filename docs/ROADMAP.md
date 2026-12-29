# Roadmap And Release Notes

## AI and voice follow-up, 28 December 2026

The [qualification report](AI_VALIDATION.md) supersedes the earlier model and
voice results below. Portable inference passed parity, but the staged model
missed its quality targets. Native Llama chat responses improved and remain
below target. The wake grammar passed a synthetic check.
[Physical trials](WINDOWS.md#supervised-checklist) remain pending.
UI redesign and Docker were excluded.

## Windows project update, 28 December 2026

**Core desktop commands passed local validation. General release remains on hold.**
Use the [Windows guide](WINDOWS.md) for launch and recovery and the
[architecture guide](ARCHITECTURE.md) for implementation details.

### Implemented

- Added a one-click launcher, isolated Python 3.12 environment, desktop
  preflight, loopback UI readiness checks and a PyInstaller package.
- Added a desktop rate limiter and separate launch and close checks. This PC
  allows Notepad, Calculator, Paint, VS Code, Spotify and VLC. The first four
  resolved locally. Spotify and VLC were unavailable during validation.
- Added Windows junction handling to local document indexing, bounded model
  downloads and JSON metadata for neural training and inference. Training
  stages candidates separately from active models.
- Updated Silero VAD handling, added cancellation of pending speech synthesis
  and introduced browser speech fallback when the first local audio chunk
  misses the 1.8-second deadline and browser synthesis is available.
- Removed the center subtitle display and its settings switch. COMM LOG is
  the conversation view. Its visibility is saved separately from typed input.
  Desktop wake labels now follow the input controls in the layout.

### Verification history

These are separate runs. The later UI changes have narrower browser coverage.

` Scope ` Recorded result `
` --- ` --- `
` Earlier Windows backend ` 279 passed, one file symlink check skipped for Windows privileges, three container checks excluded. The junction test passed. `
` Deterministic routing ` 30 standard, 12 adversarial and 15 voice cases passed. `
` Earlier frontend ` 61 unit tests, 48 UI checks and eight live integration checks passed across the tested suites. Browser coverage included Chromium, Edge, Firefox and WebKit. `
` Later frontend session reported in the development transcript ` 62 unit tests, 12 Chromium and 12 Edge checks passed. Lint, build and bundle checks passed. Two Edge live tests were skipped without a live backend. `
` Desktop and package ` Source, launcher and packaged smoke tests passed before the later UI changes. The limiter returned HTTP 429 and accepted commands after reset. `
` Workloads ` 20 restarts, 1,000 time commands, 500 fact checks and 500 settings checks passed. A separate 1,000 health requests measured 14.98 ms at the 95th percentile. `
` Synthetic speech ` SAPI to Vosk matched 100 of 100 samples from five repeated phrases. Physical microphone and speaker behavior remains unverified. `
` Security checks ` Secret and artifact scans passed. Bandit reported 62 low, zero medium and zero high findings. The frontend dependency audit reported zero advisories. `

The earlier local report is stored under `build/validation/WINDOWS-20261228.md`
on the test PC. Generated reports stay outside version control.

### Open work in priority order

1. **Dependency audits.** The Windows audit flagged Pillow 13.0.0
   (CVE-2026-137940). The older AI environment had 196 findings across
   18 packages. The audit did not cover the CUDA builds of torch and
   torchaudio. Recheck advisories, update in isolation and repeat validation.
2. **Model quality.** Keep both optional models out of the default desktop
   path. The neural candidate scored 71.83% in-domain accuracy on the
   352-case synthetic holdout and accepted 21 of 100 unrelated inputs.
   Llama scored 0/100 in three strict number-only runs and Phi scored 0/100
   once. Review formatting and answer accuracy separately before retesting.
3. **Voice and UI.** Verify the wake phrase against the installed Vosk
   vocabulary, microphone, playback, interruption and browser voice locality.
   Check wake-label duplication and overlap at different zoom levels. Review
   orb shading. The proposed full visual redesign was never applied.
4. **Latest build.** Recheck Vite preflight requests, run the live browser
   suite and repeat Firefox and WebKit coverage. Rebuild and verify the
   [Windows package](WINDOWS_RELEASE.md) with the latest frontend.
5. **Remaining Windows checks.** Supervise app launch and close confirmations,
   run the file symlink test on an eligible account, and complete the two-hour
   active and eight-hour idle runs. Docker was excluded from this review.

## Completed Foundations

- Single deterministic-first command orchestrator
- Fail-closed desktop app allowlists and confirmation checks
- Private-by-default audit logging and decision traces
- Local push-to-talk STT/TTS pipeline
- Web-safe and voice-specific container images
- Capability-specific dependency profiles and explicit data/model mounts
- Cached local STT models and privacy-safe voice-stage decision traces
- Worker process isolation (`backend/voice/worker_pool.py`) for blocking
  Vosk, faster-whisper, Piper/XTTS, and GPT4All/llama.cpp inference
- NDJSON streaming (`/command/stream`, `/voice-command/stream`) and streamed
  TTS synthesis (`/voice/synthesize/stream`)
- Session cookie + CSRF auth (`AUTH_MODE=session`, Argon2id) and fail-closed
  startup config validation (`backend/config_validation.py`)
- Bounded Piper, SAPI, and desktop subprocess execution
- Consolidated backend, frontend, Chromium/Edge Playwright, deployment, and
  evaluation CI

## Remaining Production Hardening

- Put public deployments behind HTTPS and network controls.
- Add streaming local wake-word support only after a privacy and resource
  review.
- Consider Compose profiles only if the current explicit development,
  production, and voice-overlay commands become difficult to operate.
- Consider a dedicated voice orchestrator only if voice-specific policy grows
  beyond the current thin local pipeline around the command orchestrator.
- Establish signed model manifests and release provenance.

## v0.1.0-local

Status: release candidate. Tag only after every validation gate is green.

### Hardening

- Restored the internal command outcome schema and backend test baseline.
- Removed legacy global command timestamp state and wildcard CORS fallback.
- Added fail-closed launch and close allowlists with constrained force-close.
- Made audit logs omit command and response text by default.
- Enabled typed command input and retained it when speech is unavailable.

### Voice And Quality

- Added local push-to-talk Vosk/faster-whisper STT and Piper/SAPI TTS.
- Added wake-word, inline-command, push-to-talk, permission-error, and TTS
  restart tests.
- Added ASR-style voice routing and model evaluation cases.
- Added natural `screen shot`, `sound`, and browser-tab routing variants.

### Release criteria

Before tagging, repeat backend, frontend, security and model checks on the
same candidate. Resolve or document blocked checks. Validate container
configurations separately when a container release is in scope.
