"""Generate reproducible training variants and separate development negatives."""

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def key(s):
    return " ".join(re.findall("[a-z0-9]+", s.casefold()))


def prepare(folder, originals=None):
    folder.mkdir(exist_ok=True, parents=True)

    def read(name):
        return json.loads((ROOT / "data" / f"{name}.json").read_text("utf8"))

    hold = ROOT / "data/voice_intent_acceptance.json"
    if (
        hashlib.sha256(hold.read_text("utf8").replace("\n", "\r\n").encode("utf8")).hexdigest()
        != "e466b12764bfc31c9cd70fb704a9ecf055926e133b1b35e08e075e4beed62634"
    ):
        raise ValueError("Acceptance set changed")
    reserved = {
        key(c["query"])
        for n in ("voice_intent_acceptance", "model_eval_cases", "windows_intent_holdout")
        for c in read(n)["cases"]
    }
    rows = read("model_training_cases")["cases"]
    reviewed = ROOT / "build/validation/reviewed/intents.json"
    if reviewed.exists():
        reserved.update(key(c["query"]) for c in json.loads(reviewed.read_text("utf8"))["cases"])
    if originals:
        extra = json.loads(originals.read_text("utf8"))["cases"]
        targets = {r["tag"]: 100 for r in read("intents")["intents"] if r["patterns"]}
        if (
            Counter(c["intent"] for c in extra) != targets
            or not all(c.get("reviewed") is True for c in extra)
            or len({key(c["query"]) for c in extra}) != 1800
        ):
            raise ValueError("Expected 100 unique reviewed originals for each trained label")
        rows.extend(extra)
    seen = {}
    roots = defaultdict(list)

    def add(q, t):
        k = key(q)
        if not k:
            return
        if k in reserved:
            raise ValueError("Base data overlaps independent cases")
        if seen.setdefault(k, t) != t:
            raise ValueError("Conflicting labels")
        if k not in roots[t]:
            roots[t].append(k)

    for row in read("intents")["intents"]:
        for q in row["patterns"]:
            add(q, row["tag"])
    for c in rows:
        add(c["query"], c["intent"])
    rng = random.Random(41)
    for t, phrases in roots.items():
        rng.shuffle(phrases)
        for prefix, suffix in [
            ("hey miro ", ""),
            ("", " meero"),
            ("", " please"),
            ("meero ", ""),
            ("", " my friend"),
            ("", " buddy"),
            ("um ", ""),
            ("", " today"),
            ("well ", ""),
            ("hey ", ""),
            ("", " again"),
            ("so ", ""),
            ("", " right now"),
            ("", " assistant"),
        ]:
            for q in phrases:
                if sum(v == t for v in seen.values()) >= 115:
                    break
                text = prefix + q + suffix
                if key(text) in seen or key(text) in reserved:
                    continue
                seen[key(text)] = t
                rows.append(dict(query=text, intent=t, family=q))
        for q in phrases:
            indices = [i for i, c in enumerate(q) if c.isalpha() and i > 0 and q[i - 1].isalpha()]
            if not indices or len(q) < 5:
                continue
            i = rng.choice(indices)
            text = q[:i] + q[i + 1 :]
            if key(text) not in seen and key(text) not in reserved:
                seen[key(text)] = t
                rows.append(dict(query=text, intent=t, family=q))
    negatives = [
        dict(query=prefix + topic, expected_intent="__ood__")
        for topic in "coffee|football|flights|mortgages|physics|batteries|pandas|gardening|headphones|savings|charging|electricity|hotels|spreadsheets|travel|pizza|budgeting|climate|password managers|the ocean|drums|libraries|printers|cameras|shoes|sandwiches|archaeology|bicycles|guitar|maps|penguins|trains|soap|watches|space|matrices|rockets|volcanoes|movies|mountains|concerts|airports|music|cricket|nutrition|sand|literature|magnetism|rivers|astronomy".split(
            "|"
        )
        for prefix in (
            "what can you tell me about ",
            "what causes ",
            "who knows about ",
            "please summarize ",
            "help me understand ",
            "where can I learn about ",
            "tell me something about ",
            "are there books on ",
            "give me background on ",
            "do you know about ",
            "describe ",
            "help me with ",
            "give an example of ",
            "when did we discover ",
            "explain ",
            "find articles about ",
            "what do you know about ",
            "who studies ",
            "i am interested in ",
            "what is the cost of ",
        )
    ]
    if originals and any(key(c["query"]) in reserved or key(c["query"]) in seen for c in negatives):
        raise ValueError("Development negatives overlap training or independent data")
    for name, items in [("train", rows), ("negatives", negatives)]:
        (folder / (name + ".json")).write_text(
            json.dumps(dict(cases=items), indent=1), encoding="utf8"
        )
    print(
        json.dumps(
            dict(
                counts=Counter(seen.values()),
                families={t: len(v) for t, v in roots.items()},
                negatives=len(negatives),
            )
        )
    )


def split(texts, labels, path, seed):
    import numpy as np
    from sklearn.model_selection import train_test_split

    families = (
        {
            key(c["query"]): c["family"]
            for c in json.loads(Path(path).read_text("utf8"))["cases"]
            if "family" in c
        }
        if path
        else {}
    )
    groups = defaultdict(list)
    for i, t in enumerate(texts):
        k = key(t)
        groups[(labels[i], families.get(k, k))].append(i)
    keys = list(groups)
    a, b = train_test_split(
        range(len(keys)), stratify=[k[0] for k in keys], test_size=0.2, random_state=seed
    )
    return tuple(np.array([i for j in part for i in groups[keys[j]]]) for part in (a, b))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=ROOT / "build/candidates/lab")
    parser.add_argument("--originals", type=Path)
    args = parser.parse_args()
    prepare(args.out_dir, args.originals)
