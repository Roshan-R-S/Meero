"""Read-only status. A comparison is never a release approval."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.compare_models import MODELS, status, version
from scripts.reviewed_intents import HOLDOUT
from scripts.train_v4 import frozen
from scripts.validate_project import decision, identity


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", choices=MODELS, default="llama1")
    p.add_argument("--candidate", type=Path, default=ROOT / "build/candidates/neural-v4")
    p.add_argument("--exe", type=Path, default=ROOT / "build/gpu-stage-v3/dist/Meero/Meero.exe")
    a = p.parse_args()
    reports_by_model = {r["model"]: r for r in status(version())}
    selected = reports_by_model[a.model]
    for path, count in ((HOLDOUT.with_name("originals.json"), 1800), (HOLDOUT, 1000)):
        size = len(json.loads(path.read_text("utf8"))["cases"]) if path.exists() else 0
        print(path.name, size, "of", count, "frozen" if frozen(path) else "not frozen")
    print("Selected", a.model, a.candidate.name)
    try:
        sig = identity(a.model, a.candidate, a.exe)
    except (OSError, ValueError):
        print("Windows release HOLD - missing or changed selected model")
        return 3
    reports = sorted((ROOT / "build/validation").glob("*/summary.json"), reverse=True)
    seen = set()
    ready = False
    recent_failure = False
    for path in reports:
        data = json.loads(path.read_text("utf8"))
        profile = data["profile"]
        if profile in seen or data.get("candidate_id") not in (None, sig):
            continue
        if data.get("candidate_id") is None and profile not in (
            "quick",
            "security",
            "windows",
            "performance",
        ):
            continue
        if profile == "windows-release":
            if data.get("candidate_id") != sig:
                continue
            ready = (
                not recent_failure
                and decision(data["results"], True, data["complete"])["decision"] == "READY"
                and data["decision"] == "READY"
            )
        if profile != "performance" and (not data.get("complete") or data.get("blockers")):
            recent_failure = True
        seen.add(profile)
        print(
            path.parent.name,
            profile,
            "incomplete" if not data.get("complete") else data.get("blockers", []),
        )
    if "windows-release" not in seen:
        print("No matching completed release validation.")
    if not ready:
        if selected["missing"]:
            print("Next: resume comparison for", a.model, selected["missing"])
        elif selected["failed"]:
            print("Next: investigate failed categories", selected["failed"])
        elif not frozen(HOLDOUT.with_name("originals.json")):
            print("Next: collect reviewed training phrases")
        elif not frozen(HOLDOUT):
            print("Next: finish independent evaluation collection")
        else:
            print("Next: review the latest qualification blockers")
    print("Windows release", "READY" if ready else "HOLD")
    return 0 if ready else 3


if __name__ == "__main__":
    raise SystemExit(main())
