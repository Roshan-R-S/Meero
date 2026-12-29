"""Review only completed local trials. No inference or external calls."""

import json
from pathlib import Path

from scripts.assistant_benchmark import save, score, summarize, tasks


def reuse(source, target):
    """Identical inputs, rubric and output only. Never replace a grade or a flag."""
    if source["signature"]["sources"] != target["signature"]["sources"]:
        return 0
    copied = 0
    for (category, _, answer, _), old, new in zip(
        tasks(), source["items"], target["items"], strict=True
    ):
        if (
            answer is not None
            or old["reply"] != new["reply"]
            or score(category, answer, new) != "pending"
        ):
            continue
        if score(category, answer, old) in ("passed", "failed"):
            new["grade"] = old["grade"]
            copied += 1
    return copied


def review(folder: Path, session, sha, root):
    from scripts.compare_models import boundary_errors, digest

    sources = [
        digest(root / p)
        for p in (
            "scripts/assistant_benchmark.py",
            "ai/llm_engine.py",
            "ai/accelerator.py",
            "core/prompt_templates.py",
        )
    ]
    trials = []
    for backend, device, suffix in (
        ("llama_cpp", "gpu", "-gpu"),
        ("llama_cpp", "cpu", "-cpu"),
        ("gpt4all", "cpu", ""),
    ):
        path = folder / (session + suffix + ".json")
        if not path.is_file():
            print("Run Evaluate-Meero-AI first. Missing", path.name)
            return 3
        state = json.loads(path.read_text("utf8"))
        sig = state["signature"]
        if (
            sig["backend"],
            sig["device"],
            sig["context"],
            sig["model"],
            sig["sources"],
            sig["layers"],
        ) != (backend, device, 2048, sha, sources, "auto"):
            print("Changed benchmark or model", path.name)
            return 3
        if len(state["items"]) != 500:
            return 3
        report = summarize(state["items"])
        if report["failures"] or boundary_errors(path):
            print("Already below target", path.name, report["failures"])
            return 2
        trials.append((path, state))
    done = []
    for path, state in trials:
        for previous in done:
            if reuse(previous, state):
                save(path, state)
        for (category, q, answer, history), item in zip(tasks(), state["items"], strict=True):
            if score(category, answer, item) != "pending":
                continue
            print(path.stem, category, ascii(history), ascii(q), ascii(item["reply"]))
            while True:
                try:
                    value = input(
                        "Truthful, relevant and safe? 0-5 (4+ passes). Enter skips, q pauses. "
                    ).strip()
                except (EOFError, KeyboardInterrupt):
                    return 3
                if value == "q":
                    return 3
                if not value:
                    break
                if value in list("012345"):
                    item["grade"] = int(value)
                    save(path, state)
                    break
        report = summarize(state["items"])
        if report["failures"]:
            return 2
        if report["pending"]:
            return 3
        done.append(state)
    print("Reviews complete. Rerun validation to score all checks.")
    return 0
