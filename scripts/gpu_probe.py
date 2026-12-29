"""Verify local llama.cpp GPU capability and process attribution without downloading weights."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def query(field):
    return subprocess.check_output(
        ["nvidia-smi", field, "--format=csv,noheader,nounits"], timeout=10, text=True
    ).strip()


def main():
    import importlib

    import config
    from ai.accelerator import gpu_memory
    from ai.llm_engine import LLMEngine

    llama_cpp = importlib.import_module("llama_cpp")

    print(
        json.dumps(
            dict(
                devices=query("--query-gpu=name,memory.total"),
                offload=bool(llama_cpp.llama_supports_gpu_offload()),
            )
        )
    )
    if not llama_cpp.llama_supports_gpu_offload():
        return 3
    engine = LLMEngine(config.LLM_MODEL_PATH, backend="llama_cpp", device="gpu")
    reply = engine.generate_response(
        "Return only the lowercase version of READY.", allowed_tools=[], max_tokens=8
    )
    import re

    memory = gpu_memory()
    print(json.dumps(engine.runtime_device()))
    if not memory or not re.fullmatch(r"ready[.!]?", reply.strip(), re.I):
        return 3
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(type(exc).__name__, str(exc)[:120])
        raise SystemExit(3) from exc
