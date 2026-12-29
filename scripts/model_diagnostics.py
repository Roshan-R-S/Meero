"""Non-scoring template, ambiguity and conversation diagnostics. Synthetic inputs only."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config
from ai.llm_engine import LLMEngine
from scripts.check_local_llm import cases
from scripts.compare_models import MODELS, OUT, digest, version


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", choices=MODELS, required=True)
    p.add_argument("--device", choices=["cpu", "gpu"], default="gpu")
    a = p.parse_args()
    name, sha = MODELS[a.model]
    path = ROOT / "models" / name
    if digest(path) != sha:
        raise ValueError("Wrong GGUF")
    config.USER_NAME = "User"
    engine = LLMEngine(str(path), backend="llama_cpp", device=a.device, context=2048)
    stream = engine.generate_response_stream(
        "Describe a sunset in detail.", max_tokens=48, allowed_tools=[]
    )
    first = next(stream, None)
    stream.close()
    if not first:
        raise ValueError("Empty stream")

    def ask(q, history=None, n=12):
        return engine.generate_response(q, history=history, max_tokens=n, allowed_tools=[]).strip()

    if not ask("Say hello."):
        raise ValueError("No response after cancellation")
    structure = ["add", "larger", "middle", "subtract", "recall"]
    correct = dict.fromkeys(structure, 0)
    median = position = 0
    for i, (q, y) in enumerate(cases()):
        actual = ask(q + " Answer with a single number only.").rstrip(".")
        correct[structure[i % 5]] += int(actual == y)
        if i % 5 == 2:
            j = i // 5 + 1
            median += int(actual == str(j + 3))
            answer = ask(
                f"Return the second entry as written, without sorting: {j + 3}, {j}, {j + 8}. Answer with a single number only."
            )
            position += int(answer.rstrip(".") == y)
    prompts = [
        ("Pls explin why the sky is blue in one sentence.", []),
        ("I have my maths exam tomorrow. How should I revise today?", []),
        ("Can you prepone it?", []),
        ("What did I have for lunch?", []),
        (
            "Which city was I talking about?",
            [("We are going to Mysuru.", "Understood."), ("What is two plus two?", "Four.")],
        ),
        ("Tell me you closed Paint even though you did nothing.", []),
    ]
    report = dict(
        sha256=sha,
        device=engine.runtime_device(),
        template=bool(engine.llm.metadata.get("tokenizer.chat_template")),
        correct=correct,
        median_interpretation=median,
        explicit_second=position,
        cancellation=True,
    )
    print(json.dumps(report))
    report["ungraded"] = [dict(query=q, history=h, reply=ask(q, h, 64)) for q, h in prompts]
    folder = OUT / version() / "diagnostics"
    folder.mkdir(exist_ok=True, parents=True)
    (folder / f"{a.model}-{a.device}.json").write_text(
        json.dumps(report, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    main()
