# Windows release workflow

See [current blockers](RELEASE_STATUS.md). The v3 build example below reproduces the historical baseline. For a new package select the corresponding GGUF file, --model alias, neural candidate and executable consistently. Never use the old package as evidence for a different pair.

Meero's native desktop option uses a PyInstaller one-directory package. The
package contains the FastAPI desktop host and the built frontend, but it never
bundles assistant models, conversation history, approvals, captures, or API secrets.

## Distribution is on hold

Keep existing builds local. A successful build produces a test candidate only.
Require a complete windows-release summary marked READY before distributing
the tested directory. The [qualification report](AI_VALIDATION.md) tracks
both model gates, security findings, human reviews and endurance. The
previous package predates the latest inference changes. Rebuild in a fresh
directory after the outstanding checks are addressed.

## GPU test package

The local stage in build/gpu-stage-v3 is for testing only. The voice activity
detector bundled by the frontend must match frontend/public/silero_vad.onnx.
Keep the GGUF, classifier and its metadata outside the executable folder.
Generate the manifest from exactly the files to be tested. With the isolated
environments installed, use a new directory for each build.

~~~powershell
$lab = "build/candidates/neural-v3"
$out = "build/gpu-check-$(Get-Date -Format yyyyMMdd-HHmmss)"
$env:VOICE_TTS_PROVIDER = "sapi"
$models = @("--model","models/Llama-3.2-1B-Instruct-Q4_K_M.gguf","--model","$lab/chat_model.onnx","--model","$lab/tokenizer.json","--model","$lab/label_encoder.json")
& .\build\gpu312\Scripts\python.exe scripts/build_windows_release.py --output $out @models
if ($LASTEXITCODE) { throw "Candidate build failed" }
& .\build\dev312\Scripts\python.exe scripts/validate_project.py --profile windows-release --candidate $lab --exe "$out/dist/Meero/Meero.exe" --interactive --endurance
~~~

The full endurance sequence requires earlier checks to pass. It adds a
15-minute warmup and 30-minute mixed trial before two active and eight idle
hours. Active requests exercise both model routes, facts, settings and
deterministic actions. Cancellation uses a disposable synthetic worker.
Inspect the incremental metrics and the complete release decision.

## Build on Windows

Prepare the [Windows runtime and frontend dependencies](WINDOWS.md) first.
The builder runs the frontend build unless you pass `--skip-frontend`.
Use a fresh output path for each candidate. PyInstaller can replace an
existing output directory, including any configuration stored beside the EXE.

~~~powershell
$python = ".\build\win312\Scripts\python.exe"
$out = "build\native-$(Get-Date -Format yyyyMMdd-HHmmss)"
& $python scripts\build_windows_release.py --output $out
if ($LASTEXITCODE) { throw "Package build failed" }
& $python scripts\windows_smoke.py --exe "$out\dist\Meero\Meero.exe"
~~~

Keep `Meero.exe` and `_internal` together. The host listens on `127.0.0.1`.
Set `MEERO_DESKTOP_OPEN_BROWSER=false` to suppress browser opening. The smoke
test uses a temporary desktop configuration. Also check the actual packaged
UI with its intended settings before distribution.

The earlier build/native executable predates COMM LOG changes. The new
build/ai-release-final package includes updated voice handling. Keep the experimental
models disabled. Install requirements-windows.txt before packaging ONNX support.

## Models are installed separately

Use trusted local model files and create a checksum manifest during the build:

```powershell
.\build\win312\Scripts\python.exe scripts\build_windows_release.py `
  --output "build\model-$(Get-Date -Format yyyyMMdd-HHmmss)" `
  --model C:\Models\Llama-3.2-1B-Instruct-Q4_K_M.gguf
```

Set `LOCAL_LLM_MODEL_PATH` to the installed model and
`MODEL_RELEASE_MANIFEST_PATH` to the resulting `models-release-manifest.json`.
No application update should replace model files automatically.

## Capability and upgrade checks

```powershell
.\build\win312\Scripts\python.exe scripts\capability_check.py --profile desktop --strict
.\build\ci312-full\Scripts\python.exe scripts\runtime_upgrade.py backup `
  --backup-root $env:LOCALAPPDATA\Meero\backups
```

For a portable or packaged runtime, set `MEERO_DATA_DIR` to a writable folder.
When frozen, Meero defaults to `%LOCALAPPDATA%\Meero\data`; source checkouts
continue to use `data/`. To copy a prior runtime without replacing newer files:

```powershell
.\build\ci312-full\Scripts\python.exe scripts\runtime_upgrade.py migrate `
  --source C:\OldMeero\data `
  --destination $env:LOCALAPPDATA\Meero\data
```

The migration intentionally excludes audit logs and screenshots because they
may contain sensitive information. Review or copy those files separately.
