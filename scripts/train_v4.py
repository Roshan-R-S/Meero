"""Stage only. Never publish or replace the daily model."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.intent_lab import prepare
from scripts.reviewed_intents import HOLDOUT, check


def frozen(path):
    lock = path.with_suffix(".sha256")
    return (
        path.is_file()
        and lock.is_file()
        and lock.read_text("ascii").strip() == hashlib.sha256(path.read_bytes()).hexdigest()
    )


def check_training(candidate, originals):
    from collections import Counter

    from scripts.collect_intents import quotas
    from scripts.intent_lab import key

    if not frozen(originals):
        raise ValueError("Missing or changed originals")
    rows = json.loads(originals.read_text("utf8"))["cases"]
    if (
        Counter(r["intent"] for r in rows) != Counter(quotas(True))
        or not all(r.get("reviewed") is True and key(r["query"]) for r in rows)
        or len({key(r["query"]) for r in rows}) != 1800
    ):
        raise ValueError("Invalid training collection")
    training = (candidate / "train.json").read_bytes()
    manifest = json.loads((candidate / "manifest.json").read_text("utf8"))
    if manifest["training_cases_hash"] != hashlib.sha256(training).hexdigest():
        raise ValueError("Training digest changed")
    used = {
        (key(r["query"]), r["intent"])
        for r in json.loads(training)["cases"]
        if r.get("reviewed") is True
    }
    if not all((key(r["query"]), r["intent"]) in used for r in rows):
        raise ValueError("Originals not found in training data")


def main():
    originals = HOLDOUT.with_name("originals.json")
    if not frozen(originals):
        print("HOLD - complete and freeze 1800 original phrases in Collect-Meero-Training-Data.cmd")
        return 3
    dest = ROOT / "build/candidates/neural-v4"
    if (dest / "manifest.json").exists():
        print("Existing candidate preserved. Archive it before a new training run.")
        return 3
    prepare(dest, originals)
    if HOLDOUT.with_suffix(".sha256").exists():
        check(dest)

    def run(name, *args):
        subprocess.run([sys.executable, "scripts/" + name + ".py", *args], check=True, cwd=ROOT)

    source = dest / "train.json"
    run("compare_intents", "--source", source)
    run("compare_intents", "--source", source, "--screen")
    report = json.loads((dest / "screen.json").read_text("utf8"))
    run(
        "train_and_package",
        "--v4-setting",
        report["best"],
        "--epochs",
        "60",
        "--batch",
        str(report["settings"][report["best"]]["batch"]),
        "--training-cases",
        source,
        "--out-dir",
        dest,
    )
    check_training(dest, originals)
    run("export_intent", dest)
    run("export_intent", dest, "--verify")
    print("Staged development candidate only. Run the independent evaluation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
