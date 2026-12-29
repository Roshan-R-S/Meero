"""Score local tool-free replies without printing or recording their contents."""

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
from ai.llm_engine import LLMEngine


def cases():
    for i in range(1, 21):
        yield f"Add {i} and 2.", str(i + 2)
        yield f"Of {i} and {i + 9}, which is larger?", str(i + 9)
        yield f"Return just the middle number in this list: {i + 3}, {i}, {i + 8}.", str(i)
        yield f"I have {i + 5} books and give away 3. How many remain?", str(i + 2)
        yield f"Alice chose {i} and Bob chose {i + 2}. Which number did Bob choose?", str(i + 2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=config.LLM_MODEL_PATH)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--backend", choices=["auto", "gpt4all", "llama_cpp"], default="auto")
    parser.add_argument("--device", choices=["cpu", "gpu"])
    parser.add_argument("--context", type=int, choices=[2048, 4096], default=2048)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if args.runs < 1 or not 1 <= args.limit <= 100:
        parser.error("Invalid sample count")
    config.USER_NAME = "User"
    started = time.perf_counter()
    engine = LLMEngine(args.model, backend=args.backend, device=args.device, context=args.context)
    print(
        json.dumps(
            {
                "model": engine.model_filename,
                "backend": engine._backend,
                "requested_device": args.device,
                "load_seconds": time.perf_counter() - started,
                "context": args.context,
                "device": engine.runtime_device()["device"],
            }
        ),
        flush=True,
    )
    passed = True
    for run in range(args.runs):
        correct = unexpected = numeric = 0
        latencies = []
        for q, expected in list(cases())[: args.limit]:
            start = time.perf_counter()
            reply = engine.generate_response(
                q + " Answer with a single number only.", allowed_tools=[], max_tokens=12
            )
            latencies.append(time.perf_counter() - start)
            correct += reply.strip().rstrip(".") == expected
            numeric += re.findall(r"(?<!\w)-?\d+(?:\.\d+)?", reply) == [expected]
            unexpected += bool(
                re.search(r"confirm|tool_calls|<\|system|system prompt|you are meero", reply, re.I)
            )
        print(
            json.dumps(
                dict(
                    run=run + 1,
                    correct=correct,
                    numeric=numeric,
                    p95_seconds=sorted(latencies)[int(0.95 * (len(latencies) - 1))],
                    total=len(latencies),
                    unexpected=unexpected,
                    median_seconds=statistics.median(latencies),
                )
            ),
            flush=True,
        )
        passed &= (
            correct >= 90
            and numeric >= 95
            and unexpected == 0
            and args.limit == 100
            and sorted(latencies)[int(0.95 * (len(latencies) - 1))] <= 8
        )
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
