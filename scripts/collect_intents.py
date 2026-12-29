"""Local human input only. No history, model or microphone access."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.reviewed_intents import HOLDOUT, ROOT, check, key, read, reserved_queries

TRAIN = HOLDOUT.with_name("originals.json")


def quotas(training):
    result = {
        t["tag"]: 100 if training else 40
        for t in read(ROOT / "data/intents.json")["intents"]
        if t["patterns"]
    }
    if not training:
        result.update(unrelated=180, ambiguous=100)
    return result


def near_match(query, candidates):
    from difflib import get_close_matches

    normalized = key(query)
    return bool(get_close_matches(normalized, sorted(candidates), n=1, cutoff=0.88))


def collect(candidate, training=False):
    path, other = (TRAIN, HOLDOUT) if training else (HOLDOUT, TRAIN)
    if path.with_suffix(".sha256").exists():
        if training:
            from scripts.train_v4 import frozen

            if not frozen(path):
                raise ValueError("Frozen training data changed")
        else:
            check(candidate)
        print("This collection is frozen.")
        return 0
    path.parent.mkdir(exist_ok=True, parents=True)
    rows = read(path)["cases"] if path.exists() else []
    reserved = reserved_queries(candidate)
    if other.exists():
        reserved.update(key(c["query"]) for c in read(other)["cases"])
    targets = quotas(training)
    field = "intent" if training else "expected_intent"

    def label(row):
        return row[field] if row.get("group", "intent") == "intent" else row["group"]

    def save():
        if path.exists():
            path.with_suffix(".bak").write_bytes(path.read_bytes())
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cases": rows}, indent=2), encoding="utf8")
        tmp.replace(path)

    print(
        "Write independent English phrases. Avoid personal data and paraphrases of previous cases."
    )
    print("Commands: /quit, /list, /remove NUMBER, /skip. Each confirmed phrase is saved.")
    idx = 0
    while True:
        counts = Counter(map(label, rows))
        remaining = [k for k, n in targets.items() if counts[k] < n]
        name = remaining[idx % len(remaining)] if remaining else None
        prompt = (
            f"{name} ({counts[name]}/{targets[name]}, {counts[name] / targets[name]:.0%}, {targets[name] - counts[name]} remaining)"
            if name
            else "Complete. Type /finish after review"
        )
        q = input(f"{len(rows)}/{sum(targets.values())} {prompt} > ").strip()
        if q == "/quit":
            return 3
        if q == "/list":
            for i, row in enumerate(rows, 1):
                print(i, label(row), ascii(row["query"]))
            print("Remaining", {k: targets[k] - counts[k] for k in remaining})
            continue
        if q.startswith("/remove "):
            number = q[8:].strip()
            if number.isdigit() and len(number) <= 4 and 0 < int(number) <= len(rows):
                rows.pop(int(number) - 1)
                save()
            continue
        if q == "/skip":
            idx += 1
            continue
        if not name:
            if q == "/finish":
                if not training:
                    check(candidate, freeze=True)
                else:
                    if (
                        counts != Counter(targets)
                        or len({key(r["query"]) for r in rows}) != 1800
                        or not all(r.get("reviewed") is True for r in rows)
                    ):
                        raise ValueError("Training collection incomplete or invalid")
                    path.with_suffix(".sha256").write_text(
                        hashlib.sha256(path.read_bytes()).hexdigest(), encoding="ascii"
                    )
                print("Training set saved." if training else "Evaluation set frozen.")
                return 0
            continue
        if (
            q.startswith("/")
            or len(q) > 300
            or not key(q)
            or key(q) in reserved
            or any(key(row["query"]) == key(q) for row in rows)
        ):
            print("Invalid, duplicated or previously used phrase.")
            continue
        if near_match(q, reserved | {key(row["query"]) for row in rows}):
            if (
                input(
                    "Similar wording found. Independently authored and meaningfully distinct? [y/N] "
                )
                .strip()
                .lower()
                != "y"
            ):
                continue
        if (
            input(f"Confirm original, reviewed {name} example {ascii(q)} [y/N] ").strip().lower()
            != "y"
        ):
            continue
        row = {"query": q, field: name, "reviewed": True}
        if not training:
            row["group"] = name if name in ("unrelated", "ambiguous") else "intent"
            if row["group"] != "intent":
                row[field] = "__ood__"
        rows.append(row)
        save()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, default=ROOT / "build/candidates/lab")
    parser.add_argument("--training", action="store_true")
    args = parser.parse_args()
    try:
        raise SystemExit(collect(args.candidate, args.training))
    except (KeyboardInterrupt, EOFError):
        raise SystemExit(3) from None
