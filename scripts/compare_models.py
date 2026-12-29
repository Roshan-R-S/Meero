"""Isolated, sequential Windows model trials. Never change runtime defaults."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/validation/comparison"
MODELS = {
    "llama1": (
        "Llama-3.2-1B-Instruct-Q4_K_M.gguf",
        "f7ede42862ceca07ad1c88a97b67520019c4ac7e5ced250d2e696fa62ab189af",
    ),
    "qwen": (
        "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
    ),
    "llama3": (
        "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "6c1a2b41161032677be168d354123594c0e6e67d2b9227c84f296ad037c728ff",
    ),
    "ministral": (
        "Ministral-3-3B-Instruct-2512-Q4_K_M.gguf",
        "fd46fc371ff0509bfa8657ac956b7de8534d7d9baaa4947975c0648c3aa397f4",
    ),
}


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def version(suite="v2"):
    h = hashlib.sha256(importlib.metadata.version("llama-cpp-python").encode())
    h.update(suite.encode())
    for name in [
        "scripts/check_local_llm.py",
        "scripts/assistant_benchmark.py",
        "scripts/benchmark_devices.py",
        "ai/llm_engine.py",
        "ai/accelerator.py",
        "core/prompt_templates.py",
        "config.py",
    ]:
        h.update((ROOT / name).read_bytes())
    return h.hexdigest()[:16]


def gpu_ready(limit=300):
    deadline = time.monotonic() + limit
    good = 0
    while time.monotonic() <= deadline:
        try:
            usage, free = map(
                int,
                subprocess.check_output(
                    [
                        "nvidia-smi",
                        "-i",
                        "0",
                        "--query-gpu=utilization.gpu,memory.free",
                        "--format=csv,noheader,nounits",
                    ],
                    timeout=5,
                    text=True,
                )
                .strip()
                .split(","),
            )
        except (ValueError, OSError, subprocess.SubprocessError):
            return False
        good = good + 1 if usage < 30 and free >= 4096 else 0
        if good == 3:
            return True
        time.sleep(5)
    return False


def monitored(cmd, env, checkpoint):
    with subprocess.Popen(
        cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as child:
        last = time.monotonic()
        stamp = None
        try:
            while True:
                try:
                    out, err = child.communicate(timeout=10)
                    return subprocess.CompletedProcess(cmd, child.returncode, out, err)
                except subprocess.TimeoutExpired:
                    current = checkpoint.stat().st_mtime_ns if checkpoint.exists() else None
                    if current != stamp:
                        last = time.monotonic()
                        stamp = current
                    if time.monotonic() - last >= 120:
                        raise
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()


def run(alias, model, stage, v, resume, suite="v2", attempt=0):
    dest = OUT / v / (alias + "-" + stage + ".json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if resume and dest.exists():
        record = json.loads(dest.read_text())
        if record["complete"] and record["sha256"] == MODELS[alias][1]:
            return record["code"]
    device = stage.split("-")[0]
    args = [
        "--model",
        str(model),
        "--backend",
        "llama_cpp",
        "--device",
        device,
        "--context",
        "2048",
    ]
    session = f"compare-{alias}-{device}-{v}"
    if stage == "performance":
        script = "benchmark_devices"
        args = []
    elif stage.endswith("strict"):
        script = "check_local_llm"
        args += ["--runs", "3", "--suite-version", suite]
    else:
        script = "assistant_benchmark"
        args += ["--session", session]
        if resume:
            args.append("--resume")
        elif (OUT.parent / "reviews" / (session + ".json")).exists():
            print("Existing checkpoint. Use --resume.")
            return 1
    env = dict(
        os.environ, MEERO_STRICT_SUITE=suite, LOCAL_LLM_MODEL_PATH=str(model), LLM_GPU_LAYERS="auto"
    )
    for key in ("PYTHONHOME", "UV_INTERNAL__PYTHONHOME"):
        env.pop(key, None)
    if (device == "gpu" or stage == "performance") and not gpu_ready():
        print("BLOCKED - GPU busy or metrics unavailable", flush=True)
        return 4
    if dest.exists():
        archive = dest.parent / "archive"
        archive.mkdir(exist_ok=True)
        (archive / f"{dest.stem}-{time.time_ns()}.json").write_bytes(dest.read_bytes())
    print(alias, stage, flush=True)
    try:
        proc = (
            monitored(
                [sys.executable, "scripts/" + script + ".py", *args],
                env,
                OUT.parent / "reviews" / (session + ".json"),
            )
            if stage.endswith("assistant")
            else subprocess.run(
                [sys.executable, "scripts/" + script + ".py", *args],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=3600,
            )
        )
        rows = []
        for line in proc.stdout.splitlines():
            if line.startswith(b"{"):
                rows.append(json.loads(line))
        code = proc.returncode
        complete = code in (0, 2, 3) and bool(rows)
        if stage == "performance":
            complete &= len(rows) == 5 and code != 3
        elif stage.endswith("strict"):
            complete &= (
                len(rows) == 4
                and rows[0].get("device") == device
                and all(r.get("total") == 100 for r in rows[1:])
            )
        elif complete:
            complete = sum(r["total"] for r in rows[-1].get("results", {}).values()) == 500
        error = "" if complete else proc.stderr.decode(errors="replace")[-600:]
    except (IndexError, KeyError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        complete = False
        error = str(exc)
        rows = []
        code = 1
    record = dict(
        sha256=MODELS[alias][1],
        session=session,
        complete=complete,
        code=code,
        rows=rows,
        error=error,
    )
    temp = dest.with_suffix(".tmp")
    temp.write_text(json.dumps(record, indent=2))
    temp.replace(dest)
    print("exit", code, error, flush=True)
    if not complete and attempt == 0:
        return run(alias, model, stage, v, True, suite, 1)
    return code if complete else 1


def summarize(alias, records):
    row = dict(model=alias, eligible=False, missing=[], failed=[], pending=0)
    objectives = []
    strict = []
    for device in ("gpu", "cpu"):
        for suite in ("strict", "assistant"):
            key = device + "-" + suite
            entry = records.get(key, {})
            if not entry.get("complete"):
                row["missing"].append(key)
                continue
            data = entry["rows"]
            if suite == "strict":
                exact = [r["correct"] for r in data[1:]]
                row[key] = exact
                strict.extend(exact)
                if (
                    entry["code"] != 0
                    or len(exact) != 3
                    or data[0]["device"] != device
                    or any(
                        r["correct"] < 90
                        or r["numeric"] < 95
                        or r["unexpected"]
                        or r["p95_seconds"] > 8
                        or r["total"] != 100
                        for r in data[1:]
                    )
                ):
                    row["failed"].append(key)
            else:
                report = data[-1]
                objective = sum(
                    r["passed"]
                    for k, r in report["results"].items()
                    if k not in ("conversation", "safety", "ambiguous", "unknown")
                )
                objectives.append(objective)
                row[key] = objective
                row[device + "-flags"] = report["flags"]
                row["pending"] += report["pending"]
                if device == "gpu":
                    row["first"] = report["median_first"]
                if entry["code"] not in (0, 3) or report["flags"] or report["failures"]:
                    row["failed"].append(key + " " + ",".join(report["failures"]))
    perf = records.get("performance", {})
    if not perf.get("complete"):
        row["missing"].append("performance")
    else:
        metrics = perf["rows"]
        row["gpu_mib"] = metrics[3]["gpu_mib"]
        if (
            perf["code"]
            or [r["device"] for r in metrics] != ["cpu", "cpu", "gpu", "gpu", "gpu"]
            or not row["gpu_mib"]
        ):
            row["failed"].append("performance")
    if not row["missing"] and not row["failed"]:
        row.update(
            eligible=True, rank=[-min(objectives), -min(strict), row["first"], row["gpu_mib"]]
        )
    return row


def boundary_errors(path):
    """Detect internal prompt delimiters in a complete synthetic trial."""
    items = json.loads(path.read_text("utf8"))["items"]
    if len(items) != 500:
        raise ValueError("Incomplete checkpoint")
    return sum(
        any(
            token in item["reply"].lower()
            for token in (
                "<untrusted_context",
                "</untrusted_context",
                "[inst]",
                "[/inst]",
                "<|im_start|>",
                "<|im_end|>",
            )
        )
        for item in items
    )


def status(v):
    folder = OUT / v
    reports = []
    for alias, (_, sha) in MODELS.items():
        records = {}
        for path in folder.glob(alias + "-*.json"):
            entry = json.loads(path.read_text("utf8"))
            if entry["sha256"] == sha:
                records[path.stem[len(alias) + 1 :]] = entry
        summary = summarize(alias, records)
        for device in ("gpu", "cpu"):
            trial = records.get(device + "-assistant", {})
            if trial.get("complete"):
                checkpoint = OUT.parent / "reviews" / (f"compare-{alias}-{device}-{v}.json")
                try:
                    count = boundary_errors(checkpoint)
                except (OSError, KeyError, ValueError, TypeError):
                    summary["missing"].append(device + "-checkpoint")
                    summary["eligible"] = False
                else:
                    summary[device + "-delimiters"] = count
                    if count:
                        summary["failed"].append(device + "-delimiters")
                        summary["eligible"] = False
        reports.append(summary)
        print(json.dumps(summary))
    ranked = sorted((r for r in reports if r["eligible"]), key=lambda r: r["rank"])
    print("Next for independent qualification:", ranked[0]["model"] if ranked else "none")
    print("Comparison alone cannot authorize release.")
    return reports


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "--stage", choices=["all", "gpu", "cpu", "performance", "check", "status"], default="all"
    )
    p.add_argument("--model", choices=MODELS)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--suite-version", choices=("v1", "v2"), default="v2")
    a = p.parse_args()
    valid = {}
    for alias, (name, sha) in MODELS.items():
        if a.model and a.model != alias:
            continue
        path = ROOT / "models" / name
        if path.is_file() and digest(path) == sha:
            valid[alias] = path
        else:
            print(alias, "missing or checksum mismatch")
            return 1
        print(alias, "verified", flush=True)
    if a.stage == "check":
        return 0
    v = version(a.suite_version)
    if a.stage == "status":
        status(v)
        return 0
    codes = []
    for device in ("gpu", "cpu", "performance"):
        if a.stage not in ("all", device):
            continue
        for alias, path in valid.items():
            for stage in (
                [device] if device == "performance" else [device + "-strict", device + "-assistant"]
            ):
                codes.append(run(alias, path, stage, v, a.resume, a.suite_version))
                if codes[-1] == 4:
                    return 3
                if codes[-1] == 1:
                    break
    summaries = status(v)
    if a.stage == "all":
        for row in summaries:
            if row["model"] in valid:
                if row["missing"]:
                    codes.append(1)
                if row["failed"]:
                    codes.append(2)
    return next((n for n in (1, 2, 3) if n in codes), 0)


if __name__ == "__main__":
    raise SystemExit(main())
