"""Repeatable Windows qualification. Never silently pass unavailable checks."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.compare_models import MODELS, boundary_errors, digest, gpu_ready
from scripts.hardware_trials import GROUPS, collect

PROFILES = (
    "dataset",
    "gpu",
    "quick",
    "windows",
    "security",
    "ai",
    "integration",
    "llm",
    "hardware",
    "neural",
    "voice",
    "performance",
    "windows-release",
)


REQUIRED_AI = {
    "model_eval_cases",
    "windows_intent_holdout",
    "voice_intent_acceptance",
    "reviewed-intents",
    "training-originals",
    "response-boundaries",
    "parity",
    "local-llm",
    "native-llm",
    "gpu-llm",
    "gpu-assistant",
    "native-assistant",
    "assistant-benchmark",
}


REQUIRED_WINDOWS = (
    REQUIRED_AI
    | {name for name, _, _ in GROUPS}
    | {
        "imports",
        "desktop",
        "lint",
        "format",
        "backend",
        "frontend",
        "eslint",
        "build",
        "bundle",
        "live",
        "ui",
        "desktop-smoke",
        "launcher",
        "package-smoke",
        "package-integrity",
        "cpu-recovery",
        "secrets",
        "artifacts",
        "bandit",
        "dependencies",
        "audit-source",
        "audit-windows",
        "audit-frontend",
        "audit-package",
        "audit-training",
        "training-dependencies",
        "gpu",
        "gpu-benchmark",
        "gpu-dependencies",
        "audit-gpu",
        "gpu-package",
        "dataset",
        "intent_eval_cases",
        "routing_adversarial_cases",
        "voice_eval_cases",
        "onnx-package",
        "voice",
        "voice-loopback",
        "wake-probe",
        "restarts",
        "load",
        "warmup",
        "mixed",
        "active",
        "idle",
    }
)


def package_integrity(exe, candidate, model):
    from core.release_manifest import read_manifest, sha256_file

    package = exe.resolve().parent
    manifest = read_manifest(package.parent.parent / "models-release-manifest.json")
    if not manifest or manifest.get("schema_version") != 1:
        raise ValueError("Missing package manifest")
    entries = manifest["artifacts"]
    files = [
        model,
        *(candidate / name for name in ("chat_model.onnx", "tokenizer.json", "label_encoder.json")),
    ]
    for path in files:
        matches = [row for row in entries if row["name"] == path.name]
        if (
            len(matches) != 1
            or matches[0]["bytes"] != path.stat().st_size
            or matches[0]["sha256"] != sha256_file(path)
        ):
            raise ValueError("Missing or mismatched package model")
    for item in package.rglob("*"):
        if (
            item == package / "_internal/frontend/dist/silero_vad.onnx"
            and not item.is_symlink()
            and sha256_file(item) == sha256_file(ROOT / "frontend/public/silero_vad.onnx")
        ):
            continue
        if item.is_file() and (
            item.suffix.lower() in (".gguf", ".db", ".sqlite", ".sqlite3", ".h5", ".onnx", ".pkl")
            or item.name.lower() in ("settings.json", "audit.jsonl", ".env")
        ):
            raise ValueError("Private data or model in package")
    return sha256_file(exe)


def decision(results, release, complete):
    failures = [r["check"] for r in results if r["status"] in ("FAIL", "BLOCKED")]
    passed = {r["check"] for r in results if r["status"] == "PASS"}
    missing = sorted(REQUIRED_AI - passed)
    outstanding = sorted(REQUIRED_WINDOWS - passed)
    return dict(
        decision="READY" if release and complete and not failures and not outstanding else "HOLD",
        unqualified_ai=missing,
        outstanding=outstanding,
        blockers=failures,
        complete=complete,
    )


def identity(alias, candidate, exe, suite="v2"):
    """Bind operator evidence to the selected runtime and exact staged artifacts."""
    model = ROOT / "models" / MODELS[alias][0]
    files = [
        model,
        exe,
        exe.parent.parent.parent / "models-release-manifest.json",
        ROOT / "build/validation/reviewed/intents.json",
        ROOT / "build/validation/reviewed/intents.sha256",
        ROOT / "build/validation/reviewed/originals.sha256",
        ROOT / "build/validation/reviewed/originals.json",
        *(
            candidate / name
            for name in (
                "manifest.json",
                "chat_model.h5",
                "chat_model.onnx",
                "tokenizer.json",
                "label_encoder.json",
                "train.json",
            )
        ),
        *(
            ROOT / name
            for name in (
                "ai/accelerator.py",
                "backend/orchestrator/fallback_policy.py",
                "ai/llm_engine.py",
                "config.py",
                "core/prompt_templates.py",
                "scripts/assistant_benchmark.py",
                "scripts/hardware_trials.py",
                "scripts/review_responses.py",
                "scripts/train_v4.py",
                "scripts/evaluate.py",
                "scripts/windows_smoke.py",
                "scripts/benchmark_devices.py",
                "scripts/compare_models.py",
                "scripts/gpu_probe.py",
                "scripts/reviewed_intents.py",
                "data/intents.json",
                "data/model_eval_cases.json",
                "data/windows_intent_holdout.json",
                "data/voice_intent_acceptance.json",
                "scripts/check_local_llm.py",
                "scripts/validate_project.py",
            )
        ),
    ]
    for runtime, lib in (("gpu312", "llama_cpp_python"), ("win312", "gpt4all")):
        files.extend(
            sorted(
                (ROOT / "build" / runtime / "Lib/site-packages").glob(lib + "-*.dist-info/METADATA")
            )
        )
    hashes = {str(p.resolve()): digest(p) if p.is_file() else None for p in files}
    if hashes[str(model.resolve())] != MODELS[alias][1]:
        raise ValueError("Missing or changed GGUF")
    return hashlib.sha256(json.dumps([suite, hashes], sort_keys=True).encode()).hexdigest()[:20]


def review_ready(folder, signature, session):
    required = {"local-llm", "native-llm", "gpu-llm", "gpu", "response-boundaries"}
    for path in sorted(folder.glob("*/summary.json"), reverse=True):
        report = json.loads(path.read_text("utf8"))
        if (
            report.get("candidate_id") != signature
            or report.get("session") != session
            or report.get("profile") not in ("llm", "ai", "windows-release")
        ):
            continue
        passed = {r["check"] for r in report["results"] if r["status"] == "PASS"}
        return report["complete"] and required <= passed
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="quick")
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Record a supervised hardware checklist, without storing audio",
    )
    parser.add_argument(
        "--endurance", action="store_true", help="Include explicit two-hour and eight-hour checks"
    )
    parser.add_argument("--candidate", type=Path, default=ROOT / "build/candidates/neural-v4")
    parser.add_argument("--model", choices=MODELS, default="llama1")
    parser.add_argument("--review", action="store_true")
    parser.add_argument(
        "--exe", type=Path, default=ROOT / "build/gpu-stage-v3/dist/Meero/Meero.exe"
    )
    parser.add_argument("--session", default="guided")
    parser.add_argument("--suite-version", choices=("v1", "v2"), default="v2")
    args = parser.parse_args()
    if args.profile == "windows-release" and args.suite_version != "v2":
        parser.error("Release requires audited suite v2")
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", args.session):
        parser.error("Invalid session name")
    if args.endurance and args.profile not in ("performance", "windows-release"):
        parser.error("--endurance requires performance or windows-release")
    if len(args.session) > 37:
        parser.error("Session name too long")
    if args.interactive and args.profile not in ("voice", "hardware", "windows-release"):
        parser.error("Use --interactive with hardware, voice or windows-release")
    bound = args.profile in (
        "llm",
        "ai",
        "gpu",
        "hardware",
        "voice",
        "windows-release",
        "integration",
    )
    signature = None
    if bound:
        try:
            signature = identity(args.model, args.candidate, args.exe, args.suite_version)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        args.session += "-" + signature
        os.environ.update(
            LOCAL_LLM_MODEL_PATH=str((ROOT / "models" / MODELS[args.model][0]).resolve()),
            MEERO_STRICT_SUITE=args.suite_version,
            LLM_GPU_LAYERS="auto",
            LLM_CONTEXT_SIZE="2048",
        )
        print("Qualification only", args.model, args.session)
        print("Candidate", args.candidate.resolve(), "Package", args.exe.resolve())
    if args.review and args.profile != "llm":
        parser.error("--review requires llm")
    if args.review:
        from scripts.review_responses import review

        if not review_ready(ROOT / "build/validation", signature, args.session):
            print(
                "HOLD - complete passing strict checks for this session before scoring responses."
            )
            return 3
        return review(ROOT / "build/validation/reviews", args.session, MODELS[args.model][1], ROOT)
    output = ROOT / "build" / "validation" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output.mkdir(parents=True)
    results = []
    py = sys.executable
    runtime = ROOT / "build/win312/Scripts/python.exe"
    host = str(runtime) if runtime.is_file() else py
    portable = ROOT / "build/ai312/Scripts/python.exe"
    parity_host = str(portable) if portable.exists() else host
    gpu = ROOT / "build/gpu312/Scripts/python.exe"
    training = ROOT / "build/training/Scripts/python.exe"
    evaluator = str(training) if training.exists() else py
    pnpm = shutil.which("pnpm.cmd") or "pnpm"
    env = dict(os.environ, HF_HUB_OFFLINE="1", MEERO_TEST_MODEL_DIR=str(args.candidate.resolve()))
    # uv may inject its own stdlib path. Child environments select their own Python.
    for key in ("PYTHONHOME", "UV_INTERNAL__PYTHONHOME"):
        env.pop(key, None)
    env["MEERO_E2E_PYTHON"] = py
    release = args.profile == "windows-release"

    def record(name, status, elapsed=0, reason=""):
        results.append(dict(check=name, status=status, seconds=round(elapsed, 3), reason=reason))
        print(name, status, reason, flush=True)
        write_summary(False)

    def write_summary(complete):
        gate = decision(results, release, complete)
        (output / "summary.json").write_text(
            json.dumps(
                dict(
                    profile=args.profile,
                    candidate_id=signature,
                    session=args.session,
                    suite_version=args.suite_version,
                    model=args.model if bound else None,
                    python=sys.version,
                    results=results,
                    **gate,
                ),
                indent=2,
            ),
            encoding="utf8",
        )
        (output / "summary.md").write_text(
            "# Windows validation - "
            + gate["decision"]
            + "\n\n"
            + "\n".join(
                f"- {r['status']}  {r['check']} ({r['seconds']} s) {r['reason']}" for r in results
            )
            + "\n",
            encoding="utf8",
        )

    def run(name, *cmd, frontend=False, extra=None, timeout=1200, skips=False):
        start = time.monotonic()
        path = output / (name + ".log")
        try:
            with path.open("w", encoding="utf8") as f:
                p = subprocess.run(
                    cmd,
                    cwd=ROOT / "frontend" if frontend else ROOT,
                    env={**env, **(extra or {})},
                    stdout=f,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                )
            status = (
                "PASS"
                if p.returncode == 0
                else (
                    "BLOCKED"
                    if p.returncode == 3
                    and name
                    in (
                        "assistant-benchmark",
                        "gpu-assistant",
                        "native-assistant",
                        "gpu",
                        "gpu-benchmark",
                    )
                    else "FAIL"
                )
            )
            if (
                name.startswith("audit-")
                and status == "PASS"
                and "could not be audited" in path.read_text(errors="replace")
            ):
                status = "BLOCKED"
            if skips and status == "PASS" and " skipped" in path.read_text(errors="replace"):
                status = "BLOCKED"
            record(
                name,
                status,
                time.monotonic() - start,
                f"See {path.name}" if status != "PASS" else "",
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            record(name, "BLOCKED", time.monotonic() - start, type(exc).__name__)

    print(output, flush=True)
    if release or args.profile in ("windows", "quick", "integration"):
        run("imports", py, "verify_changes.py")
        run(
            "desktop",
            host,
            "scripts/capability_check.py",
            "--profile",
            "desktop",
            "--strict",
            extra={"VOICE_TTS_PROVIDER": "sapi"},
        )
        run("lint", py, "-m", "ruff", "check", ".")
        run("format", py, "-m", "ruff", "format", "--check", ".")
        run(
            "backend",
            py,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-q",
            "-rs",
            "-k",
            "not dockerfiles and not compose",
            f"--junitxml={output / 'backend.xml'}",
            skips=True,
        )
        run("frontend", pnpm, "exec", "vitest", "run", frontend=True)
        run("eslint", pnpm, "lint", frontend=True)
    if release or args.profile in ("windows", "integration"):
        run("build", pnpm, "run", "build", frontend=True)
        run("bundle", pnpm, "run", "check:bundle", frontend=True)
        for live in (False, True):
            run(
                "live" if live else "ui",
                pnpm,
                "exec",
                "playwright",
                "test",
                "fullstack.spec.js" if live else "app.spec.js",
                "--project=chromium",
                "--project=msedge",
                "--project=firefox",
                "--project=webkit",
                "--workers=1" if live else "--workers=3",
                "--reporter=list",
                frontend=True,
                extra={"MEERO_EXTENDED_BROWSERS": "1", "E2E_LIVE_BACKEND": str(int(live))},
                skips=True,
            )
        run("desktop-smoke", host, "scripts/windows_smoke.py")
        run("launcher", host, "scripts/windows_smoke.py", "--launcher")
        if args.exe.exists():
            run("package-smoke", host, "scripts/windows_smoke.py", "--exe", str(args.exe.resolve()))
        else:
            record("package-smoke", "BLOCKED", reason="Build the Windows package first")
    if release or args.profile in ("security", "quick"):
        run("secrets", py, "scripts/secret_scan.py")
        run("artifacts", py, "scripts/check_artifact_hygiene.py")
    if release or args.profile == "security":
        run(
            "bandit",
            "uvx",
            "bandit",
            "-r",
            "backend",
            "core",
            "ai",
            "nlu",
            "scripts",
            "app_launcher.py",
            "config.py",
            "verify_changes.py",
            "-ll",
        )
        run("dependencies", "uv", "pip", "check", "--python", host)
        environments = {"source": py, "windows": host}
        if gpu.exists():
            environments["gpu"] = str(gpu)
            run("gpu-dependencies", "uv", "pip", "check", "--python", str(gpu))
        if training.exists():
            environments["training"] = str(training)
            run("training-dependencies", "uv", "pip", "check", "--python", str(training))
        for label, python in environments.items():
            run(
                "audit-" + label,
                "uvx",
                "pip-audit",
                "--path",
                str(Path(python).parents[1] / "Lib/site-packages"),
                "--progress-spinner",
                "off",
            )
        if portable.exists():
            run(
                "audit-package",
                "uvx",
                "pip-audit",
                "--path",
                str(portable.parents[1] / "Lib/site-packages"),
                "--progress-spinner",
                "off",
            )
        run("audit-frontend", pnpm, "audit", "--json", frontend=True)
    if release or args.profile == "gpu":
        if gpu_ready():
            run("gpu", gpu, "scripts/gpu_probe.py")
        else:
            record("gpu", "BLOCKED", reason="Insufficient GPU headroom or telemetry unavailable")
        if results[-1]["status"] == "PASS":
            run("gpu-benchmark", gpu, "scripts/benchmark_devices.py")
        else:
            record("gpu-benchmark", "BLOCKED", reason="GPU must pass device attribution first")
    reviewed = False
    if release or args.profile in ("dataset", "ai", "neural", "integration"):
        from scripts.reviewed_intents import HOLDOUT, check
        from scripts.train_v4 import check_training

        try:
            check_training(args.candidate.resolve(), HOLDOUT.with_name("originals.json"))
            record("training-originals", "PASS")
        except (OSError, KeyError, TypeError, AttributeError, ValueError):
            record(
                "training-originals",
                "BLOCKED",
                reason="Need verified originals and matching training manifest",
            )

        try:
            check(args.candidate.resolve())
            reviewed = True
            record("dataset", "PASS")
        except FileNotFoundError:
            record("dataset", "BLOCKED", reason="Missing reviewed dataset or freeze file")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            record("dataset", "FAIL", reason="Invalid reviewed dataset " + type(exc).__name__)
    if release or args.profile in ("ai", "neural", "integration"):
        for data in ("intent_eval_cases", "routing_adversarial_cases", "voice_eval_cases"):
            run(
                data,
                py,
                "scripts/evaluate_routes.py",
                "--eval-cases",
                f"data/{data}.json",
                "--min-intent-accuracy",
                "1.0",
            )
        candidate = args.candidate.resolve()
        if not (candidate / "manifest.json").is_file():
            record("neural", "BLOCKED", reason="No staged candidate")
        else:
            run("parity", parity_host, "scripts/export_intent.py", candidate, "--verify")
            if (release or args.profile == "integration") and args.exe.exists():
                run(
                    "onnx-package",
                    parity_host,
                    "scripts/windows_smoke.py",
                    "--exe",
                    args.exe.resolve(),
                    "--neural",
                    candidate,
                )
                if release:
                    try:
                        checksum = package_integrity(
                            args.exe, candidate, ROOT / "models" / MODELS[args.model][0]
                        )
                    except (KeyError, TypeError, OSError, ValueError):
                        record(
                            "package-integrity",
                            "FAIL",
                            reason="Check package contents and model manifest",
                        )
                    else:
                        record("package-integrity", "PASS", reason="EXE SHA256 " + checksum)
                    run(
                        "cpu-recovery",
                        gpu,
                        "scripts/windows_smoke.py",
                        "--exe",
                        args.exe.resolve(),
                        "--models",
                        "--neural",
                        candidate,
                        "--exercise",
                        "--require-cpu",
                        extra={
                            "CUDA_VISIBLE_DEVICES": "-1",
                            "LLM_DEVICE": "auto",
                            "LLM_BACKEND": "auto",
                        },
                    )
                    run(
                        "gpu-package",
                        gpu,
                        "scripts/windows_smoke.py",
                        "--exe",
                        args.exe.resolve(),
                        "--models",
                        "--neural",
                        candidate,
                        "--require-gpu",
                        "--exercise",
                    )
            suites = {
                name: ROOT / "data" / (name + ".json")
                for name in (
                    "model_eval_cases",
                    "windows_intent_holdout",
                    "voice_intent_acceptance",
                )
            }
            if reviewed:
                suites["reviewed-intents"] = HOLDOUT
            for data, source in suites.items():
                run(
                    data,
                    evaluator,
                    "scripts/evaluate.py",
                    "--min-accuracy",
                    "0.95",
                    "--min-selective-accuracy",
                    "0.97",
                    "--min-per-intent-coverage",
                    "0.8",
                    "--max-ood-false-accept",
                    "0.03",
                    "--training-cases",
                    candidate / "train.json"
                    if (candidate / "train.json").exists()
                    else ROOT / "data/model_training_cases.json",
                    "--model",
                    candidate / "chat_model.h5",
                    "--tokenizer",
                    candidate / "tokenizer.json",
                    "--label-encoder",
                    candidate / "label_encoder.json",
                    "--eval-cases",
                    source,
                    "--out",
                    output / (data + ".json"),
                )
    if release or args.profile in ("ai", "llm"):
        run(
            "local-llm",
            host,
            "scripts/check_local_llm.py",
            "--suite-version",
            args.suite_version,
            "--backend",
            "gpt4all",
            "--device",
            "cpu",
            timeout=3600,
        )
        for device in ("cpu", "gpu"):
            prefix = "native" if device == "cpu" else "gpu"
            if device == "gpu" and not any(r["check"] == "gpu" for r in results):
                if gpu_ready():
                    run("gpu", gpu, "scripts/gpu_probe.py")
                else:
                    record(
                        "gpu",
                        "BLOCKED",
                        reason="Insufficient GPU headroom or telemetry unavailable",
                    )
            if device == "gpu" and not any(
                r["check"] == "gpu" and r["status"] == "PASS" for r in results
            ):
                record("gpu-llm", "BLOCKED", reason="No verified GPU")
                record("gpu-assistant", "BLOCKED", reason="No verified GPU")
                continue
            options = ["--backend", "llama_cpp", "--device", device]
            run(
                prefix + "-llm",
                gpu,
                "scripts/check_local_llm.py",
                *options,
                "--suite-version",
                args.suite_version,
                timeout=3600,
            )
            run(
                prefix + "-assistant",
                gpu,
                "scripts/assistant_benchmark.py",
                *options,
                "--session",
                args.session + "-" + device,
                "--resume",
                timeout=10800,
            )
        run(
            "assistant-benchmark",
            host,
            "scripts/assistant_benchmark.py",
            "--backend",
            "gpt4all",
            "--session",
            args.session,
            "--resume",
            timeout=10800,
        )
        try:
            leaks = sum(
                boundary_errors(output.parent / "reviews" / (args.session + suffix + ".json"))
                for suffix in ("-gpu", "-cpu", "")
            )
        except (OSError, KeyError, TypeError, ValueError):
            record("response-boundaries", "BLOCKED", reason="Incomplete reply inventory")
        else:
            record(
                "response-boundaries",
                "FAIL" if leaks else "PASS",
                reason=f"{leaks} internal delimiters",
            )
    if release or args.profile == "voice":
        run(
            "voice",
            host,
            "scripts/capability_check.py",
            "--profile",
            "voice",
            "--strict",
            extra={"VOICE_TTS_PROVIDER": "sapi"},
        )
        run("voice-loopback", host, "scripts/windows_voice_check.py", "--count", "100")
        run("wake-probe", host, "scripts/windows_voice_check.py", "--wake-probe")
    if release and decision(results, True, False)["unqualified_ai"]:
        for name, _, _ in GROUPS:
            record(name, "BLOCKED", reason="Both AI models must qualify before physical trials")
    elif release or args.profile in ("hardware", "voice"):
        for name, status, info in collect(
            args.interactive and sys.stdin.isatty(),
            output.parent / "hardware" / (args.session + ".json"),
        ):
            record(name, status, reason=info)
    if release or args.profile == "performance":
        run("restarts", host, "scripts/windows_smoke.py", "--count", "20", "--requests", "50")
        run("load", host, "scripts/windows_workload.py")
        phases = [("active", 7200), ("idle", 28800)]
        if release:
            phases = [("warmup", 900), ("mixed", 1800), *phases]
        for name, seconds in phases:
            if release and decision(results, release, False)["unqualified_ai"]:
                record(name, "BLOCKED", reason="Both AI models must qualify before endurance")
            elif release and (
                any(r["status"] != "PASS" for r in results)
                or set(decision(results, True, False)["outstanding"])
                - {phase for phase, _ in phases}
            ):
                record(name, "BLOCKED", reason="Resolve prerequisite checks first")
            elif args.endurance:
                run(
                    name,
                    gpu if release else host,
                    "scripts/windows_smoke.py",
                    "--metrics",
                    output / (name + ".jsonl"),
                    *(
                        [
                            "--models",
                            "--require-gpu",
                            "--exe",
                            args.exe.resolve(),
                            "--neural",
                            args.candidate.resolve(),
                        ]
                        if release
                        else []
                    ),
                    "--seconds",
                    str(seconds),
                    "--requests",
                    "1000",
                    *(["--active"] if name in ("active", "mixed") else []),
                    timeout=seconds + 300,
                )
            else:
                record(name, "BLOCKED", reason="Requires --endurance")
    if release and identity(args.model, args.candidate, args.exe, args.suite_version) != signature:
        record("candidate-changed", "FAIL", reason="Artifacts changed during qualification")
    record("Docker", "DEFERRED", reason="Excluded from Windows qualification")
    write_summary(True)
    gate = decision(results, release, True)
    print("Windows release", gate["decision"])
    return int(gate["decision"] != "READY" if release else bool(gate["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())
