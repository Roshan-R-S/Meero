# Windows release workflow

Meero's native desktop option uses a PyInstaller one-directory package. The
package contains the FastAPI desktop host and the built frontend, but it never
bundles models, conversation history, approvals, captures, or API secrets.

## Build on Windows

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-packaging.txt
cd frontend
pnpm install --frozen-lockfile
pnpm run build
cd ..
.\.venv\Scripts\python.exe scripts\build_windows_release.py --version 1.0.0
```

The executable listens only on `127.0.0.1`. It opens the local UI by default;
set `MEERO_DESKTOP_OPEN_BROWSER=false` to prevent that.

## Models are installed separately

Use trusted local model files and create a checksum manifest during the build:

```powershell
.\.venv\Scripts\python.exe scripts\build_windows_release.py `
  --version 1.0.0 `
  --model C:\Models\Llama-3.2-1B-Instruct-Q4_K_M.gguf
```

Set `LOCAL_LLM_MODEL_PATH` to the installed model and
`MODEL_RELEASE_MANIFEST_PATH` to the resulting `models-release-manifest.json`.
No application update should replace model files automatically.

## Capability and upgrade checks

```powershell
.\.venv\Scripts\python.exe scripts\capability_check.py --strict
.\.venv\Scripts\python.exe scripts\runtime_upgrade.py backup `
  --backup-root $env:LOCALAPPDATA\Meero\backups
```

For a portable or packaged runtime, set `MEERO_DATA_DIR` to a writable folder.
When frozen, Meero defaults to `%LOCALAPPDATA%\Meero\data`; source checkouts
continue to use `data/`. To copy a prior runtime without replacing newer files:

```powershell
.\.venv\Scripts\python.exe scripts\runtime_upgrade.py migrate `
  --source C:\OldMeero\data `
  --destination $env:LOCALAPPDATA\Meero\data
```

The migration intentionally excludes audit logs and screenshots because they
may contain sensitive information. Review or copy those files separately.
