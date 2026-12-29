"""Freeze independent, operator-reviewed Windows intent acceptance data locally."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.intent_lab import key

HOLDOUT = ROOT / "build/validation/reviewed/intents.json"


def read(path):
    return json.loads(path.read_text("utf8"))


def reserved_queries(candidate):
    data = ROOT / "data"
    queries = {
        key(q) for intent in read(data / "intents.json")["intents"] for q in intent["patterns"]
    }
    paths = [
        data / (name + ".json")
        for name in (
            "model_training_cases",
            "model_eval_cases",
            "windows_intent_holdout",
            "voice_intent_acceptance",
        )
    ]
    paths.extend(
        candidate / name for name in ("train.json", "negatives.json") if (candidate / name).exists()
    )
    originals = HOLDOUT.with_name("originals.json")
    if originals.exists():
        paths.append(originals)
    for path in paths:
        for row in read(path)["cases"]:
            queries.add(key(row["query"]))
            if "family" in row:
                queries.add(key(row["family"]))
    return queries


def validate(rows, labels, reserved):
    seen = set(reserved)
    counts = Counter()
    if len(labels) != 18 or len(rows) != 1000:
        raise ValueError("Expected 18 classes and 1000 reviewed cases")
    for i, row in enumerate(rows, 1):
        label = row["expected_intent"]
        group = row["group"]
        query = key(row["query"])
        if not query or query in seen or row.get("reviewed") is not True:
            raise ValueError(f"Row {i} is empty, duplicated, overlaps prior data or lacks review")
        seen.add(query)
        if group == "intent" and label in labels:
            counts[label] += 1
        elif group in ("unrelated", "ambiguous") and label == "__ood__":
            counts[group] += 1
        else:
            raise ValueError(f"Invalid group or label on row {i}")
    if counts != Counter({**dict.fromkeys(labels, 40), "unrelated": 180, "ambiguous": 100}):
        raise ValueError("Need 40 examples per intent, 180 unrelated and 100 ambiguous cases")
    return counts


def check(candidate, freeze=False, path=HOLDOUT):
    lock = path.with_suffix(".sha256")
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    labels = {row["tag"] for row in read(ROOT / "data/intents.json")["intents"] if row["patterns"]}
    encoder = candidate / "label_encoder.json"
    if encoder.exists() and sorted(read(encoder)) != sorted(labels):
        raise ValueError("Candidate labels differ from trained intents")
    validate(json.loads(payload)["cases"], labels, reserved_queries(candidate))
    if freeze:
        with lock.open("x", encoding="ascii") as file:
            file.write(digest)
    if lock.read_text("ascii").strip() != digest:
        raise ValueError("Frozen cases changed")
    print("Reviewed acceptance dataset verified", digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, default=ROOT / "build/candidates/lab")
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    check(args.candidate, args.freeze)
