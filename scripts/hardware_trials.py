"""Operator-scored trials. Does not activate devices, save speech or control apps."""

import json
import math
from hashlib import sha256

GROUPS = [
    ("quiet commands", 30, 0.95),
    ("noisy commands", 30, 0.85),
    ("varied distance", 20, 0.85),
    ("varied speech speed", 20, 0.85),
    ("quiet wake", 50, 0.95),
    ("noisy wake", 50, 0.85),
    ("similar phrases rejected", 100, 0.99),
    ("ordinary speech rejected", 100, 0.99),
    ("self speech rejected", 30, 1),
    ("disabled wake rejected", 20, 1),
    ("passive hours without activation", 1, 1),
    ("speaker playback and interruption", 5, 1),
    ("microphone permission recovery", 1, 1),
    ("device reconnect", 1, 1),
    *(
        (name + " launch, cancel and confirmed close", 3, 1)
        for name in ("Notepad", "Calculator", "Paint", "VS Code", "Spotify", "VLC")
    ),
]


def collect(interactive, checkpoint=None):
    version = sha256(json.dumps(GROUPS).encode()).hexdigest()
    counts = {}
    if interactive and checkpoint and checkpoint.exists():
        saved = json.loads(checkpoint.read_text("utf8"))
        if saved["version"] != version:
            raise ValueError("Checklist changed. Start a new session.")
        counts = saved["counts"]
        if not isinstance(counts, dict) or set(counts) - {g[0] for g in GROUPS}:
            raise ValueError("Invalid trial groups")
    if interactive:
        print(
            "Use docs/WINDOWS.md. Enter successful trial counts only after completing the whole group. Blank skips. Enter q to stop."
        )
    for name, total, minimum in GROUPS:
        if name in counts:
            count = counts[name]
            if type(count) is not int or not 0 <= count <= total:
                raise ValueError("Invalid saved count")
            yield (
                name,
                "PASS" if count >= math.ceil(minimum * total) else "FAIL",
                f"Saved observation {count}/{total}",
            )
            continue
        while interactive:
            try:
                answer = input(f"{name} ({total} trials) successful count: ").strip()
            except (EOFError, KeyboardInterrupt):
                answer = "q"
            if answer.lower() == "q":
                interactive = False
            if not answer or not interactive:
                break
            if answer.isdecimal() and len(answer) <= 3 and int(answer) <= total:
                count = int(answer)
                if checkpoint:
                    counts[name] = count
                    checkpoint.parent.mkdir(parents=True, exist_ok=True)
                    tmp = checkpoint.with_suffix(".tmp")
                    tmp.write_text(
                        json.dumps(dict(version=version, counts=counts)), encoding="utf8"
                    )
                    tmp.replace(checkpoint)
                yield (
                    name,
                    "PASS" if count >= math.ceil(minimum * total) else "FAIL",
                    f"Operator observed {count}/{total} ({count / total:.1%})",
                )
                break
            print("Enter a count within the trial total or press Enter to skip.")
        else:
            yield name, "BLOCKED", "Requires a supervised session"
            continue
        if not interactive or not answer:
            yield name, "BLOCKED", "Incomplete operator trials"
