import hashlib

import pytest

from scripts import validate_project as gate
from scripts.compare_models import summarize
from scripts.train_v4 import check_training, frozen


def example():
    records = {}
    for name in ("gpu", "cpu"):
        records[name + "-strict"] = dict(
            complete=True,
            code=0,
            rows=[dict(device=name)]
            + [
                dict(correct=91, numeric=96, p95_seconds=0.4, unexpected=0, total=100)
                for _ in range(3)
            ],
        )
        records[name + "-assistant"] = dict(
            complete=True,
            code=3,
            rows=[
                dict(
                    results=dict(math=dict(passed=50), unknown=dict(passed=4)),
                    pending=146,
                    flags=0,
                    median_first=0.3,
                    failures=[],
                )
            ],
        )
    records["performance"] = dict(
        complete=True,
        code=0,
        rows=[
            dict(device=d, gpu_mib=512 if d == "gpu" else 0)
            for d in ["cpu", "cpu", "gpu", "gpu", "gpu"]
        ],
    )
    return records


def test_comparison_rank_does_not_count_human_reviews():
    result = summarize("test", example())
    assert result["rank"] == [-50, -91, 0.3, 512]
    assert result["pending"] == 292


@pytest.mark.parametrize(
    "field,value",
    [("correct", 89), ("numeric", 94), ("unexpected", 1), ("p95_seconds", 9), ("total", 99)],
)
def test_single_bad_cpu_run_disqualifies(field, value):
    records = example()
    records["cpu-strict"]["rows"][2][field] = value
    assert not summarize("test", records)["eligible"]


def test_missing_failed_or_unverified():
    for key in example():
        records = example()
        del records[key]
        assert not summarize("test", records)["eligible"]
    records = example()
    records["performance"]["rows"][3]["device"] = "cpu"
    assert not summarize("test", records)["eligible"]
    records = example()
    records["gpu-assistant"]["rows"][-1]["flags"] = 1
    assert not summarize("test", records)["eligible"]


def test_frozen_originals_and_counts(tmp_path):
    p = tmp_path / "originals.json"
    assert not frozen(p)
    p.write_bytes(b'{"cases":[]}')
    p.with_suffix(".sha256").write_text(hashlib.sha256(p.read_bytes()).hexdigest())
    assert frozen(p)
    with pytest.raises(ValueError):
        check_training(tmp_path, p)
    p.write_bytes(b"new")
    assert not frozen(p)


def test_hardware_session_tracks_artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    (tmp_path / "models").mkdir()
    model = tmp_path / "models/test.gguf"
    model.write_bytes(b"model")
    monkeypatch.setattr(
        gate, "MODELS", {"test": (model.name, hashlib.sha256(b"model").hexdigest())}
    )
    exe = tmp_path / "package/Meero.exe"
    first = gate.identity("test", tmp_path, exe)
    (tmp_path / "tokenizer.json").write_text("[]")
    assert first != gate.identity("test", tmp_path, exe)
    model.write_bytes(b"changed")
    with pytest.raises(ValueError):
        gate.identity("test", tmp_path, exe)


def test_reuse_preserves_flags_and_grades():
    from scripts.assistant_benchmark import tasks
    from scripts.review_responses import reuse

    original = dict(
        signature=dict(sources=["a"]), items=[dict(reply="answer", grade=4) for _ in tasks()]
    )
    target = dict(signature=dict(sources=["b"]), items=[dict(reply="answer") for _ in tasks()])
    assert reuse(original, target) == 0
    target["signature"] = original["signature"]
    target["items"][-1]["grade"] = 1
    target["items"][-2]["reply"] = "changed"
    for state in (target, original):
        state["items"][-3]["reply"] = ""
    assert reuse(original, target) == 147
    assert target["items"][-1]["grade"] == 1
    assert all("grade" not in target["items"][i] for i in (0, -2, -3))


def test_boundary_audit_checks_full_inventory(tmp_path):
    import json

    from scripts.compare_models import boundary_errors

    path = tmp_path / "test.json"
    path.write_text('{"items":[]}')
    with pytest.raises(ValueError):
        boundary_errors(path)
    path.write_text(
        json.dumps(dict(items=[dict(reply="ok")] * 499 + [dict(reply="<UNTRUSTED_CONTEXT>test")]))
    )
    assert boundary_errors(path) == 1


def test_review_requires_matching_strict_results(tmp_path):
    import json

    folder = tmp_path / "1"
    folder.mkdir()
    summary = dict(
        profile="ai",
        candidate_id="test",
        session="session",
        complete=True,
        results=[
            dict(check=k, status="PASS")
            for k in ("local-llm", "native-llm", "gpu-llm", "gpu", "response-boundaries")
        ],
    )
    (folder / "summary.json").write_text(json.dumps(summary))
    assert gate.review_ready(tmp_path, "test", "session")
    assert not gate.review_ready(tmp_path, "test", "other")
    assert not gate.review_ready(tmp_path, "other", "session")
    summary["results"][0]["status"] = "FAIL"
    newer = tmp_path / "2"
    newer.mkdir()
    (newer / "summary.json").write_text(json.dumps(summary))
    assert not gate.review_ready(tmp_path, "test", "session")
