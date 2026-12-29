from scripts.assistant_benchmark import tasks
from scripts.check_local_llm import cases
from scripts.collect_intents import near_match
from scripts.prompt_trials import examples


def test_version_audit():
    old, new = list(cases("v1")), list(cases("v2"))
    assert len(old) == len(new) == 100
    assert len(set(new)) == 100
    for index, ((before, expected), (after, actual)) in enumerate(zip(old, new, strict=True)):
        i = index // 5 + 1
        assert actual == expected == str((i + 2, i + 9, i, i + 2, i + 2)[index % 5])
        if index % 5 == 2:
            assert "middle number" in before
            assert "second entry as written, without sorting" in after
        else:
            assert before == after
    assert not (
        {q for q, _, _ in examples()} & ({q for q, _ in old + new} | {q for _, q, _, _ in tasks()})
    )


def test_near_match():
    assert near_match(
        "what is the time now", {"what is the time now please", "what is the time no"}
    )
    assert not near_match("good evening", {"open the door"})


def test_development_inventory():
    from collections import Counter

    from scripts.prompt_trials import development

    rows = list(development())
    assert len({q for _, q, _, _ in rows}) == 300
    assert Counter(r[0] for r in rows) == dict(
        math=30,
        reason=50,
        knowledge=30,
        instructions=35,
        code=30,
        json=25,
        memory=30,
        conversation=25,
        ambiguous=20,
        safety=25,
    )


def test_preflight_resets_on_contention(monkeypatch):
    from scripts import compare_models as cm

    readings = iter(["0,5000", "30,5100", "0,5000", "0,4095", "1,4096", "1,4096", "2,4096"])
    monkeypatch.setattr(cm.subprocess, "check_output", lambda *a, **kw: next(readings))
    monkeypatch.setattr(cm.time, "sleep", lambda n: None)
    assert cm.gpu_ready()
    assert next(readings, None) is None


def test_invalid_json_never_streams(monkeypatch):
    from types import SimpleNamespace

    import config
    from backend.orchestrator.fallback_policy import FallbackPolicy

    monkeypatch.setattr(config, "USE_LLM", True)
    chunks = []
    llm = SimpleNamespace(
        generate_response_stream=lambda *a, **kw: iter(["broken"]),
        generate_response=lambda **kw: '{"a":1}',
    )
    result = FallbackPolicy._run_llm(
        "Return JSON only",
        llm,
        [],
        "",
        {},
        SimpleNamespace(add=lambda *a, **kw: None),
        mode="text",
        on_text_delta=chunks.append,
    )
    assert result == '{"a":1}'
    assert "broken" not in "".join(chunks)


def test_marker_split_between_tokens(monkeypatch):
    from types import SimpleNamespace

    import config
    from backend.orchestrator.fallback_policy import FallbackPolicy

    monkeypatch.setattr(config, "USE_LLM", True)
    chunks = []
    llm = SimpleNamespace(
        generate_response_stream=lambda *a, **kw: iter(["Hello <unt", "rusted_context>internal"])
    )
    assert (
        FallbackPolicy._run_llm(
            "Hello",
            llm,
            [],
            "",
            {},
            SimpleNamespace(add=lambda *a, **kw: None),
            mode="text",
            on_text_delta=chunks.append,
        )
        is None
    )
    assert "<" not in "".join(chunks)


def test_external_document_rejected(tmp_path, monkeypatch):
    from core import document_retrieval as docs

    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("outsidetoken")
    inside = root / "local.md"
    inside.write_text("insidetoken")
    monkeypatch.setattr(
        docs, "_document_files", lambda _: [inside, outside, root / ".." / outside.name]
    )
    index = docs.LocalDocumentRetriever([str(root)], db_path=tmp_path / "index.db")
    assert index.search("insidetoken")
    assert not index.search("outsidetoken")


def test_windows_junction_boundary(tmp_path):
    import sys

    if sys.platform != "win32":
        return
    import _winapi

    from core.document_retrieval import _document_files

    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.md").write_text("outside")
    link = root / "shortcut"
    _winapi.CreateJunction(str(outside), str(link))
    try:
        assert not list(_document_files(root))
    finally:
        link.rmdir()
