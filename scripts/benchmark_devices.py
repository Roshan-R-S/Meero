"""Run each configuration in a fresh process. Record only aggregate synthetic metrics."""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def measure(device, context, layers):
    import psutil

    import config
    from ai.llm_engine import LLMEngine
    from scripts.check_local_llm import cases

    config.USER_NAME = "User"
    start = time.perf_counter()
    engine = LLMEngine(
        config.LLM_MODEL_PATH,
        backend="llama_cpp",
        device=device,
        context=context,
        gpu_layers=layers,
    )
    load = time.perf_counter() - start
    timings = []
    first = []
    correct = tokens = 0
    for q, y in list(cases(os.getenv("MEERO_STRICT_SUITE", "v2")))[:20]:
        start = time.perf_counter()
        chunks = []
        for tok in engine.generate_response_stream(
            q + " Answer with a single number only.", allowed_tools=[], max_tokens=12
        ):
            if not chunks:
                first.append(time.perf_counter() - start)
            chunks.append(tok)
        timings.append(time.perf_counter() - start)
        reply = "".join(chunks).strip()
        tokens += len(engine.llm.tokenize(reply.encode(), add_bos=False))
        correct += reply.rstrip(".") == y
    print(
        json.dumps(
            dict(
                **engine.runtime_device(),
                context=context,
                load_seconds=load,
                correct=correct,
                median=statistics.median(timings),
                p95=sorted(timings)[18],
                first=statistics.median(first) if first else None,
                tokens_per_second=tokens / sum(timings),
                rss=psutil.Process().memory_info().rss,
            )
        )
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs=3)
    args = parser.parse_args()
    if args.case:
        measure(args.case[0], int(args.case[1]), args.case[2])
        return 0
    results = []
    for device, context, layers in [
        ("cpu", 2048, "auto"),
        ("cpu", 4096, "auto"),
        ("gpu", 2048, "6"),
        ("gpu", 2048, "auto"),
        ("gpu", 4096, "auto"),
    ]:
        run = subprocess.run(
            [sys.executable, __file__, "--case", device, str(context), layers],
            text=True,
            capture_output=True,
            timeout=240,
        )
        if run.returncode:
            print(json.dumps(dict(device=device, context=context, blocked=True)), flush=True)
            return 3
        result = json.loads(run.stdout.splitlines()[-1])
        print(json.dumps(result), flush=True)
        results.append(result)
    return (
        0
        if results[3]["median"] < results[0]["median"]
        and results[3]["correct"] >= results[0]["correct"]
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
