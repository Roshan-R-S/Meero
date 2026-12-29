"""Compare the development finalist against frozen cases in an isolated process."""

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import prompt_templates
from scripts import assistant_benchmark, check_local_llm
from scripts.prompt_trials import (
    MODELS,
    OPTIONS,
    ROOT,
    config,
    development,
    digest,
    engine,
    gpu_ready,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("trial", choices=("sample", "strict", "assistant"))
    args = parser.parse_args()
    config.USER_NAME = "User"
    name, sha = MODELS["qwen"]
    path = ROOT / "models" / name
    if digest(path) != sha:
        raise ValueError("Changed GGUF")
    if not gpu_ready():
        return 3
    text = engine.get_system_prompt() + " " + OPTIONS["reason"]
    engine.get_system_prompt = prompt_templates.get_system_prompt = lambda: text
    if args.trial == "sample":
        model = engine.LLMEngine(str(path), backend="llama_cpp", device="gpu", context=2048)
        for cat, q, y, _ in list(development())[30:40]:
            if cat == "reason":
                print(
                    y,
                    repr(
                        "".join(model.generate_response_stream(q, allowed_tools=[], max_tokens=48))
                    ),
                )
        return 0
    strict = args.trial == "strict"
    sys.argv = [sys.argv[0], "--model", str(path), "--backend", "llama_cpp", "--device", "gpu"]
    if strict:
        return check_local_llm.main()
    session = "reason-" + hashlib.sha256(text.encode()).hexdigest()[:16]
    sys.argv.extend(["--session", session, "--resume"])
    return assistant_benchmark.main()


if __name__ == "__main__":
    raise SystemExit(main())
