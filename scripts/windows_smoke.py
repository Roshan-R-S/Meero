"""Launch an isolated desktop host, check the UI and real commands, then stop that host only."""

import argparse
import concurrent.futures
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]


sys.path.insert(0, str(ROOT))
MIX = (
    "actions",
    "neural_net",
    "local_llm",
    "facts",
    "actions",
    "settings",
    "neural_net",
    "local_llm",
    "cancel",
    "actions",
)


def workload(client, index):
    from core.action_result import ActionCancelled, CancellationToken

    task = MIX[index % len(MIX)]
    if task == "facts":
        data = dict(key="color", value=f"blue{index}", session_id="endurance")
        client.post("/facts", json=data).raise_for_status()
        items = (
            client.get("/facts", params={"session_id": "endurance"})
            .raise_for_status()
            .json()["facts"]
        )
        if not any(x["key"] == data["key"] and x["value"] == data["value"] for x in items):
            raise RuntimeError("Fact round trip failed")
    elif task == "settings":
        client.get("/settings").raise_for_status()
    elif task == "cancel":
        from threading import Timer

        from backend.voice.worker_pool import SupervisedVoiceWorker

        token = CancellationToken()
        worker = SupervisedVoiceWorker("test", "synthetic")
        timer = Timer(0.1, token.cancel)
        try:
            worker.call("ping", "", timeout=10)
            timer.start()
            try:
                worker.call("sleep", 2, timeout=5, cancellation_token=token)
            except ActionCancelled:
                if worker.call("echo", "recovered", timeout=10) != "recovered":
                    raise RuntimeError("Worker recovery failed")
                client.get("/health").raise_for_status()
            else:
                raise RuntimeError("Cancellation signal lost")
        finally:
            timer.cancel()
            worker.close()
    else:
        q = {
            "actions": "what time is it",
            "neural_net": "good to see you",
            "local_llm": "Explain photosynthesis in one short sentence.",
        }[task]
        result = (
            client.post(
                "/command",
                json={"command": q, "mode": "text", "session_id": f"trial-{index}"},
                timeout=15,
            )
            .raise_for_status()
            .json()
        )
        actual = result["metadata"]["engine"]
        if (
            actual != task
            or not result["response"].strip()
            or result["action_status"] in ("error", "failed", "rate_limited")
        ):
            raise RuntimeError(f"Expected {task}, received {actual}")
    return task


def run(
    exe=None,
    count=1,
    requests=100,
    seconds=0,
    models=False,
    active=False,
    launcher=False,
    neural=None,
    metrics=None,
    require_gpu=False,
    require_cpu=False,
    exercise=False,
):
    durations = []
    timings = []
    samples = []
    monitoring = []
    for cycle in range(count):
        with tempfile.TemporaryDirectory(prefix="Meero test ", ignore_cleanup_errors=True) as temp:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            apps = "notepad,calculator,paint,vscode,spotify,vlc"
            env = dict(
                os.environ,
                APP_LAUNCH_ALLOWLIST=apps,
                APP_CLOSE_ALLOWLIST=apps,
                MEERO_SUPERVISED="1",
                MEERO_DATA_DIR=temp,
                MEERO_DESKTOP_OPEN_BROWSER="false",
                MEERO_DESKTOP_PORT=str(port),
                MEERO_MODEL_DIR=str(ROOT / "models"),
                SERVE_FRONTEND="true",
                USE_NEURAL_NET="false",
                USE_LLM=str(models),
                VOICE_TTS_PROVIDER="sapi",
                LOCAL_DESKTOP_MODE="true",
                WEB_SAFE_MODE="false",
                RATE_LIMIT_BACKEND="local",
                HF_HUB_OFFLINE="1",
                RATE_LIMIT_COOLDOWN="0",
            )
            if models:
                if require_gpu:
                    env.update(LLM_BACKEND="llama_cpp", LLM_DEVICE="gpu")
                import config

                env["LOCAL_LLM_MODEL_PATH"] = str(Path(config.LLM_MODEL_PATH).resolve())
            if neural:
                env.update(
                    MEERO_MODEL_DIR=str(Path(neural).resolve()),
                    MEERO_NEURAL_BACKEND="onnx",
                    USE_NEURAL_NET="true",
                    VOSK_MODEL_PATH=str(ROOT / "models/local-stt/vosk-en-us"),
                )
            cmd = (
                [str(Path(exe).resolve())]
                if exe
                else [sys.executable, "-m", "backend.desktop_main"]
            )
            if launcher:
                cmd = ["cmd.exe", "/d", "/c", "Start-Meero.cmd"]
                for key in (
                    "APP_LAUNCH_ALLOWLIST",
                    "APP_CLOSE_ALLOWLIST",
                    "VOICE_TTS_PROVIDER",
                    "LOCAL_DESKTOP_MODE",
                    "WEB_SAFE_MODE",
                    "RATE_LIMIT_BACKEND",
                    "SERVE_FRONTEND",
                    "USE_NEURAL_NET",
                ):
                    env.pop(key, None)
                if not models:
                    env.pop("USE_LLM", None)
            start = time.perf_counter()
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False
            ) as client:
                proc = subprocess.Popen(
                    cmd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    cwd=temp if exe else ROOT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdout=sys.stdout,
                    stderr=sys.stderr,
                )
                children = []
                try:
                    while time.perf_counter() - start < 90:
                        if proc.poll() is not None:
                            raise RuntimeError(f"Startup failed: {proc.returncode}")
                        try:
                            if client.get("/health").json() == {"status": "ok"}:
                                break
                        except httpx.TransportError:
                            time.sleep(0.1)
                    else:
                        raise TimeoutError("Server startup")
                    durations.append(time.perf_counter() - start)
                    ui = client.get("/ui/")
                    if ui.status_code != 200 or 'id="root"' not in ui.text:
                        raise RuntimeError("UI not served")

                    def health(_):
                        begin = time.perf_counter()
                        client.get("/health").raise_for_status()
                        return (time.perf_counter() - begin) * 1000

                    with concurrent.futures.ThreadPoolExecutor(8) as pool:
                        timings.extend(pool.map(health, range(requests)))
                    response = client.post(
                        "/command", json={"command": "what time is it", "mode": "text"}
                    )
                    response.raise_for_status()
                    if "the time is" not in response.json()["response"].lower():
                        raise RuntimeError("Time command failed")
                    status = client.get("/model/status").raise_for_status().json()
                    if status["rate_limit"] != {"backend": "local", "ready": True}:
                        raise RuntimeError("Local limiter unavailable")
                    if neural:
                        for _ in range(100):
                            state = status["neural_net"]
                            if state["loaded"] and state["name"] == "chat_model.onnx":
                                print("ONNX ready")
                                break
                            if state["status"] in ("disabled", "error"):
                                raise RuntimeError("Staged ONNX load failed")
                            time.sleep(0.1)
                            status = client.get("/model/status").raise_for_status().json()
                        else:
                            raise TimeoutError("Staged neural startup")
                    if models:
                        for _ in range(120):
                            if status["gguf_llm"]["loaded"]:
                                if require_cpu and status["gguf_llm"]["device"] != "cpu":
                                    raise RuntimeError("Expected CPU recovery")
                                if require_gpu and status["gguf_llm"]["device"] != "gpu":
                                    raise RuntimeError("Expected GPU inference")
                                print(
                                    json.dumps(
                                        {
                                            key: status["gguf_llm"].get(key)
                                            for key in ("backend", "device", "loaded")
                                        }
                                    )
                                )
                                break
                            if status["gguf_llm"]["status"] in ("missing", "error"):
                                raise RuntimeError(
                                    "LLM unavailable: " + status["gguf_llm"]["status"]
                                )
                            time.sleep(0.5)
                            status = client.get("/model/status").raise_for_status().json()
                        else:
                            raise RuntimeError("LLM startup failed")
                    if exercise:
                        for idx in (1, 2, 3, 5, 8, 0):
                            print(workload(client, idx), flush=True)
                    for i in range(10):
                        r = client.post(
                            "/command", json={"command": "what time is it", "mode": "text"}
                        )
                        if r.status_code != (429 if i >= (6 if exercise else 9) else 200):
                            raise RuntimeError(f"Rate limit mismatch at {i}: {r.status_code}")
                    until = time.monotonic() + seconds
                    next_tick = time.monotonic()
                    step = 0
                    while time.monotonic() < until:
                        next_tick += 10
                        task = "idle"
                        latency = health(0)
                        if active and time.monotonic() < until - 1 and len(samples) >= 7:
                            task = workload(client, step if models and neural else 0)
                            step += 1
                        parent = psutil.Process(proc.pid)
                        samples.append(
                            sum(
                                p.memory_info().rss
                                for p in [parent, *parent.children(recursive=True)]
                                if p.is_running()
                            )
                        )
                        tree = [parent, *parent.children(recursive=True)]
                        monitoring.append(
                            dict(
                                task=task,
                                health_ms=latency,
                                workers=len(tree) - 1,
                                threads=sum(p.num_threads() for p in tree),
                                handles=sum(p.num_handles() for p in tree)
                                if os.name == "nt"
                                else None,
                                system_cpu=psutil.cpu_percent(),
                            )
                        )
                        if models or neural:
                            current = client.get("/model/status").raise_for_status().json()
                            if (models and not current["gguf_llm"]["loaded"]) or (
                                neural and not current["neural_net"]["loaded"]
                            ):
                                raise RuntimeError("Model became unavailable during endurance")
                        if require_gpu:
                            from ai.accelerator import gpu_memory

                            if current["gguf_llm"]["device"] != "gpu":
                                raise RuntimeError("Unexpected GPU fallback")
                            if len(samples) % 6 == 1:
                                usage = max(
                                    (
                                        gpu_memory(p.pid) or 0
                                        for p in tree
                                        if p.memory_info().rss > 100 * 1024 * 1024
                                    ),
                                    default=0,
                                )
                                if not usage:
                                    raise RuntimeError("GPU measurement unavailable")
                                monitoring[-1]["gpu_mib"] = usage
                        if metrics:
                            with metrics.open("a", encoding="utf8") as stream:
                                stream.write(
                                    json.dumps(
                                        dict(
                                            **monitoring[-1],
                                            rss_bytes=samples[-1],
                                            elapsed=time.perf_counter() - start,
                                        )
                                    )
                                    + "\n"
                                )
                        if time.monotonic() - next_tick > 30:
                            raise RuntimeError("Monitoring interrupted")
                        time.sleep(max(0, min(next_tick, until) - time.monotonic()))
                    if active and models and neural and seconds >= 1800 and step < 10:
                        raise RuntimeError("Incomplete workload mix")
                finally:
                    if proc.poll() is None:
                        children = psutil.Process(proc.pid).children(recursive=True)
                        (Path(temp) / ".stop").touch()
                        try:
                            proc.wait(timeout=20)
                        except subprocess.TimeoutExpired:
                            proc.terminate()
                            proc.wait(timeout=10)
                            raise RuntimeError("Desktop host failed to shut down gracefully")
                    _, remaining = psutil.wait_procs(children, timeout=3)
                    for child in remaining:
                        if child.is_running():
                            child.terminate()
                    if remaining:
                        raise RuntimeError("Orphaned test worker")
                    if proc.returncode:
                        raise RuntimeError(f"Unclean exit {proc.returncode}")
    p95 = statistics.quantiles(timings, n=100)[94]
    print(
        json.dumps(
            dict(
                cycles=count,
                health_requests=len(timings),
                startup_seconds=durations,
                p95_ms=p95,
                rss_bytes=samples,
                monitoring=monitoring,
            )
        )
    )

    if seconds >= 1800 and len(samples) < 0.9 * seconds / 10:
        raise RuntimeError("Insufficient monitoring samples")
    if len(samples) >= 180:
        before = statistics.median(samples[:90])
        after = statistics.median(samples[-90:])
        if after - before > max(0.1 * before, 100 * 1024 * 1024):
            raise RuntimeError("Sustained memory increase")
        health_times = [s["health_ms"] for s in monitoring]
        if statistics.median(health_times[-90:]) > 1.2 * statistics.median(health_times[:90]):
            raise RuntimeError("Sustained latency increase")
    if p95 > 500:
        raise RuntimeError("Health p95 exceeded 500 ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--exe")
    target.add_argument("--launcher", action="store_true")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--models", action="store_true")
    parser.add_argument("--require-gpu", action="store_true")
    parser.add_argument("--require-cpu", action="store_true")
    parser.add_argument("--exercise", action="store_true")
    parser.add_argument("--metrics", type=Path)
    parser.add_argument("--neural", type=Path)
    parser.add_argument("--active", action="store_true")
    args = parser.parse_args()
    if args.require_cpu and (args.require_gpu or not args.models):
        parser.error("CPU recovery requires --models without --require-gpu")
    if args.require_gpu and not args.models:
        parser.error("GPU verification needs --models")
    if args.neural and args.launcher:
        parser.error("Test neural artifacts separately from the launcher")
    if args.requests < 2 or args.count < 1 or args.seconds < 0:
        parser.error("Need at least two requests, one cycle and nonnegative duration")
    run(**vars(args))
