"""Local progress report. Never print phrase text."""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.collect_intents import HOLDOUT, TRAIN, key, quotas, read
from scripts.reviewed_intents import check
from scripts.train_v4 import frozen


def report(rows, training):
    targets = quotas(training)
    field = "intent" if training else "expected_intent"
    counts = Counter(r[field] if r.get("group", "intent") == "intent" else r["group"] for r in rows)
    phrases = [key(r["query"]) for r in rows]
    repeated = Counter(" ".join(q.split()[:3]) for q in phrases if len(q.split()) >= 4)
    return dict(
        count=len(rows),
        remaining={k: v - counts[k] for k, v in targets.items()},
        percent={k: round(100 * counts[k] / v, 1) for k, v in targets.items()},
        repeated_prefix_groups=sum(n >= 10 for n in repeated.values()),
        valid=counts == Counter(targets)
        and len(set(phrases)) == len(rows)
        and all(phrases)
        and all(r.get("reviewed") is True for r in rows),
    )


def main():
    seen = set()
    valid = True
    for path in (TRAIN, HOLDOUT):
        rows = read(path)["cases"] if path.exists() else []
        result = report(rows, path == TRAIN)
        phrases = {key(r["query"]) for r in rows}
        result.update(overlap=len(seen & phrases), frozen=frozen(path))
        seen.update(phrases)
        print(path.name, json.dumps(result))
        valid &= result["valid"] and result["frozen"] and not result["overlap"]
    if valid:
        check(ROOT / "build/candidates/lab")
    return 0 if valid else 3


if __name__ == "__main__":
    raise SystemExit(main())
