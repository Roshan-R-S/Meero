import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..', '..');

const candidates = [
  ...(process.env.MEERO_E2E_PYTHON ? [process.env.MEERO_E2E_PYTHON] : []),
  path.join(repoRoot, '.venv', 'Scripts', 'python.exe'),
  path.join(repoRoot, '.venv', 'bin', 'python'),
  'python',
];
const pythonExe = candidates.find((candidate) => candidate === 'python' || fs.existsSync(candidate));
const tempDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'meero-e2e-'));

const child = spawn(
  pythonExe,
  ['-m', 'uvicorn', 'backend.app:app', '--host', '127.0.0.1', '--port', '8000'],
  {
    cwd: repoRoot,
    stdio: 'inherit',
    env: {
      ...process.env,
      MEERO_DATA_DIR: tempDataDir,
      WEB_SAFE_MODE: 'true',
      LOCAL_DESKTOP_MODE: 'false',
      USE_NEURAL_NET: 'false',
      USE_LLM: 'false',
      REQUIRE_API_KEY: 'false',
      PROTECT_METRICS: 'false',
      MEERO_API_KEY: '',
      AUTH_MODE: 'api_key',
      SERVE_FRONTEND: 'true',
      RATE_LIMIT_COOLDOWN: '0',
      CORS_ORIGINS: 'http://127.0.0.1:5175,http://localhost:5175',
    },
  },
);

const cleanup = () => {
  try {
    child.kill();
  } catch {
    // Ignore child kill errors on shutdown.
  }
  try {
    fs.rmSync(tempDataDir, { recursive: true, force: true });
  } catch {
    // Ignore temp dir cleanup errors on Windows file locks.
  }
};

process.on('SIGINT', () => {
  cleanup();
  process.exit(0);
});
process.on('SIGTERM', () => {
  cleanup();
  process.exit(0);
});
child.on('exit', (code) => {
  try {
    fs.rmSync(tempDataDir, { recursive: true, force: true });
  } catch {
    // Best-effort cleanup.
  }
  process.exit(code ?? 0);
});
