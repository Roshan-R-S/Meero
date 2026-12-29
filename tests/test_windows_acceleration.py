from types import SimpleNamespace

import pytest

from ai import accelerator
from scripts import collect_intents
from scripts.windows_smoke import MIX


def test_partial_offload(monkeypatch):
    monkeypatch.setattr(accelerator, "supports_offload", lambda: True)
    values = iter([0, 777])
    monkeypatch.setattr(accelerator, "gpu_memory", lambda: next(values))
    attempts = []

    def factory(**args):
        attempts.append(args["n_gpu_layers"])
        if len(attempts) == 1:
            raise MemoryError
        return object()

    _, status = accelerator.load_native(factory, "local", "auto", 2048, "auto")
    assert attempts == [-1, 12]
    assert status["device"] == "gpu" and status["gpu_mib"] == 777


def test_unverified_device_closes_before_cpu(monkeypatch):
    monkeypatch.setattr(accelerator, "supports_offload", lambda: True)
    monkeypatch.setattr(accelerator, "gpu_memory", lambda: None)
    monkeypatch.setattr(accelerator.time, "sleep", lambda _: None)
    calls = []

    def factory(**args):
        calls.append(args["n_gpu_layers"])
        return SimpleNamespace(close=lambda: calls.append("closed"))

    _, status = accelerator.load_native(factory, "local", "auto", 2048, "auto")
    assert calls == [-1, "closed", 0]
    assert status["device"] == "cpu" and status["fallback_reason"] == "gpu_unverified"
    with pytest.raises(RuntimeError, match="gpu_unverified"):
        accelerator.load_native(factory, "local", "gpu", 2048, "auto")


def test_gpu_unavailable(monkeypatch):
    monkeypatch.setattr(accelerator, "supports_offload", lambda: False)
    with pytest.raises(RuntimeError, match="gpu_unsupported"):
        accelerator.load_native(None, "local", "gpu", 2048, "auto")
    model, status = accelerator.load_native(lambda **kw: kw, "local", "auto", 2048, "auto")
    assert model["n_gpu_layers"] == 0
    assert status["fallback_reason"] == "gpu_unsupported"


def test_collection_resume_and_review(tmp_path, monkeypatch):
    path = tmp_path / "intents.json"
    monkeypatch.setattr(collect_intents, "HOLDOUT", path)
    monkeypatch.setattr(collect_intents, "TRAIN", tmp_path / "originals.json")
    monkeypatch.setattr(collect_intents, "reserved_queries", lambda _: {"reserved"})
    answers = iter(["reserved!", "test one", "y", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert collect_intents.collect(tmp_path) == 3
    assert len(collect_intents.read(path)["cases"]) == 1
    answers = iter(["Test one!", "/remove 1", "another phrase", "y", "/quit"])
    assert collect_intents.collect(tmp_path) == 3
    assert collect_intents.read(path)["cases"][0]["query"] == "another phrase"
    assert sum(collect_intents.quotas(False).values()) == 1000
    assert sum(collect_intents.quotas(True).values()) == 1800


def test_workload_distribution():
    assert {k: MIX.count(k) for k in MIX} == dict(
        actions=3, neural_net=2, local_llm=2, facts=1, settings=1, cancel=1
    )


@pytest.mark.parametrize(
    "retry,expected",
    [
        ("Please clarify.", "Please clarify."),
        ('{"tool_calls":[{"tool":"open_app","args":{}}]}', None),
    ],
)
def test_retry_does_not_authorize_tools(monkeypatch, retry, expected):
    import config
    from backend.orchestrator.fallback_policy import FallbackPolicy

    monkeypatch.setattr(config, "USE_LLM", True)
    calls = []

    def generate(user_input, **kwargs):
        assert user_input == "A question"
        if calls:
            assert "clarification" in kwargs["memory_summary"]
        calls.append(kwargs["allowed_tools"])
        return "" if len(calls) == 1 else retry

    result = FallbackPolicy._run_llm(
        "A question",
        SimpleNamespace(generate_response=generate),
        [],
        "",
        {},
        SimpleNamespace(add=lambda *a, **k: None),
        mode="text",
    )
    assert result == expected
    assert calls == [(), ()]


def test_package_integrity(tmp_path):
    from core.release_manifest import build_manifest, write_manifest
    from scripts.validate_project import package_integrity

    exe = tmp_path / "dist/Meero/Meero.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"test")
    files = [
        tmp_path / f
        for f in ("local.gguf", "chat_model.onnx", "tokenizer.json", "label_encoder.json")
    ]
    for f in files:
        f.write_bytes(b"demo")
    write_manifest(
        build_manifest(files, application_version="test"), tmp_path / "models-release-manifest.json"
    )
    assert package_integrity(exe, tmp_path, files[0])
    private = exe.parent / "history.db"
    private.touch()
    with pytest.raises(ValueError, match="Private"):
        package_integrity(exe, tmp_path, files[0])
    files[2].write_bytes(b"diff")
    with pytest.raises(ValueError, match="mismatched"):
        package_integrity(exe, tmp_path, files[0])
