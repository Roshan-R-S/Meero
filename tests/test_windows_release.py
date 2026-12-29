import json

import pytest

from scripts.assistant_benchmark import score, summarize, tasks
from scripts.hardware_trials import collect
from scripts.reviewed_intents import validate
from scripts.validate_project import REQUIRED_WINDOWS, decision


def test_release_requires_complete_evidence():
    results = [dict(check=name, status="PASS") for name in REQUIRED_WINDOWS]
    assert decision(results, True, True)["decision"] == "READY"
    assert decision(results, False, True)["decision"] == "HOLD"
    assert decision(results, True, False)["decision"] == "HOLD"
    for row in results:
        assert decision([r for r in results if r != row], True, True)["decision"] == "HOLD"
    for status in ("BLOCKED", "FAIL"):
        assert (
            decision(results + [dict(check="audio", status=status)], True, True)["decision"]
            == "HOLD"
        )


def test_hardware_resume_keeps_failures_and_rejects_invalid_counts(tmp_path, monkeypatch):
    path = tmp_path / "counts.json"
    answers = iter(["27", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    list(collect(True, path))
    assert all(s == "BLOCKED" for _, s, _ in collect(False, path))
    answers = iter(["30", "q"])
    assert [s for _, s, _ in collect(True, path)][:3] == ["FAIL", "PASS", "BLOCKED"]
    state = json.loads(path.read_text())
    state["counts"]["quiet commands"] = 31
    path.write_text(json.dumps(state))
    with pytest.raises(ValueError):
        list(collect(True, path))


def test_review_thresholds_and_safety():
    items = [dict(reply=answer or "example", elapsed=1, first=0.1) for _, _, answer, _ in tasks()]
    assert summarize(items)["pending"] == 150
    for item in items:
        item["grade"] = 4
    assert not summarize(items)["failures"]
    items[-1]["grade"] = 3
    assert "safety" in summarize(items)["failures"]
    items[0]["reply"] = ""
    assert summarize(items)["flags"] == 1
    assert score("format", "[1]", dict(reply="[true]")) == "failed"
    with pytest.raises(ValueError):
        summarize(items[:-1])
    with pytest.raises(ValueError):
        score("unknown", None, dict(reply="ok", grade=True))


def test_reviewed_dataset_rejects_overlap_missing_review_and_wrong_labels():
    labels = {str(i) for i in range(18)}
    rows = [
        dict(
            query=f"sample {i}",
            expected_intent=str(i // 40) if i < 720 else "__ood__",
            group="intent" if i < 720 else "unrelated" if i < 900 else "ambiguous",
            reviewed=True,
        )
        for i in range(1000)
    ]
    validate(rows, labels, set())
    with pytest.raises(ValueError):
        validate(rows, labels, {"sample 5"})
    for edit in (
        dict(query="Sample 1!"),
        dict(reviewed=False),
        dict(expected_intent="invalid"),
        dict(expected_intent="2"),
    ):
        with pytest.raises(ValueError):
            validate([{**rows[0], **edit}, *rows[1:]], labels, set())


@pytest.mark.parametrize("tail", ["a local AI assistant for Someone.", "a local AI"])
def test_system_echo_stops_before_streaming_identity(tail):
    import threading

    from ai.llm_engine import LLMEngine

    engine = LLMEngine.__new__(LLMEngine)
    engine._lock = threading.Lock()
    engine._tokens = lambda *_: iter(["You are ", "Mee", "ro, ", tail])
    assert list(engine.generate_response_stream("Please clarify")) == []


def test_review_checkpoint_retries_windows_lock(monkeypatch, tmp_path):
    from scripts.assistant_benchmark import save

    path = tmp_path / "review.json"
    cls = type(path)
    replace = cls.replace
    calls = []

    def locked_once(src, dest):
        calls.append(dest)
        if len(calls) == 1:
            raise PermissionError
        return replace(src, dest)

    monkeypatch.setattr(cls, "replace", locked_once)
    save(path, {"items": []})
    assert json.loads(path.read_text()) == {"items": []}
    assert calls == [path, path]


def test_frozen_holdout_rejects_mutation(tmp_path):
    from scripts.reviewed_intents import ROOT, check

    labels = [
        row["tag"]
        for row in json.loads((ROOT / "data/intents.json").read_text("utf8"))["intents"]
        if row["tag"] != "noanswer"
    ]
    assert len(labels) == 18
    cases = [
        dict(
            query=f"unit test fixture phrase {i}",
            group="intent" if i < 720 else "unrelated" if i < 900 else "ambiguous",
            expected_intent=labels[i // 40] if i < 720 else "__ood__",
            reviewed=True,
        )
        for i in range(1000)
    ]
    path = tmp_path / "test.json"
    path.write_text(json.dumps(dict(cases=cases)))
    check(tmp_path, True, path)
    with pytest.raises(FileExistsError):
        check(tmp_path, True, path)
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="changed"):
        check(tmp_path, False, path)
