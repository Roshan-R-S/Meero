import json
import threading
from types import SimpleNamespace

import pytest

from ai.llm_engine import LLMEngine
from backend.voice.wake_word import LocalWakeWordDetector
from scripts.assistant_benchmark import tasks
from scripts.hardware_trials import collect
from scripts.intent_lab import split


def test_portable_encoding(tmp_path):
    pytest.importorskip("numpy")
    from ai.desktop_intent import Encoder

    config = dict(
        word_index=json.dumps({"<OOV>": 1, "hello": 2, "rare": 3}),
        filters="!?",
        lower=True,
        split=" ",
        char_level=False,
        num_words=3,
        oov_token="<OOV>",
    )
    vocab = tmp_path / "tokens.json"
    labels = tmp_path / "labels.json"
    vocab.write_text(json.dumps(dict(class_name="Tokenizer", config=config)))
    labels.write_text('["one","two"]')
    encoder = Encoder(vocab, labels)
    assert encoder.encode(
        ["Hello!", "hello rare what", "", "hello hello hello unknown"], 3
    ).tolist() == [[0, 0, 2], [2, 1, 1], [0, 0, 0], [2, 2, 2]]
    labels.write_text('["two","two"]')
    with pytest.raises(ValueError):
        Encoder(vocab, labels)


@pytest.mark.parametrize(
    "values,ids,expected",
    [
        ([0.99, 0.01], [0, 0], False),
        ([0.99, 0.01], [1, 1, 2], False),
        ([0.51, 0.49], [2, 2], False),
        ([0.9, 0.1], [2, 3], True),
        ([float("nan"), 0.2], [2], False),
        ([0.97, 0.9], [2], False),
    ],
)
def test_rejection_policy(values, ids, expected):
    np = pytest.importorskip("numpy")
    from ai.desktop_intent import eligible

    assert eligible(values, np.asarray(ids), 1) == expected


def test_llm_stream_stops_across_chunks_and_drains():
    stopped = []

    def generate(prompt, callback, **kwargs):
        try:
            for tok in ["answer", "\nUs", "er:", "invented turn"]:
                if not callback(1, tok):
                    break
                yield tok
        finally:
            stopped.append(True)

    engine = LLMEngine.__new__(LLMEngine)
    engine._lock = threading.Lock()
    engine.llm = SimpleNamespace(generate=generate)
    engine._backend = "gpt4all"
    assert engine.generate_response("question") == "answer"
    assert stopped == [True]


def test_native_template_preserves_context():
    def native(messages, **kwargs):
        assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
        assert messages[-1]["content"] == "  My Query  "
        yield {"choices": [{"delta": {"content": "Ready"}}]}

    engine = LLMEngine.__new__(LLMEngine)
    engine.llm = SimpleNamespace(
        metadata={"tokenizer.chat_template": "native"}, create_chat_completion=native
    )
    engine._lock = threading.Lock()
    engine._backend = "llama_cpp"
    assert engine.generate_response("  My Query  ", [("last", "reply")]) == "Ready"


def test_disabled_detector_skips_audio(monkeypatch):
    monkeypatch.setattr("config.LOCAL_WAKE_WORD_ENABLED", False)
    assert not LocalWakeWordDetector(SimpleNamespace(provider="test")).detect(b"").detected


def test_no_supervision_no_pass():
    assert all(status == "BLOCKED" for _, status, _ in collect(False))


def test_count_validation(monkeypatch):
    values = iter(["31", "28", "26", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(values))
    assert [s for _, s, _ in collect(True)][:3] == ["FAIL", "PASS", "BLOCKED"]


def test_group_split_preserves_variants(tmp_path):
    pytest.importorskip("sklearn")
    source = tmp_path / "train.json"
    source.write_text(json.dumps({"cases": [{"query": "hello friend", "family": "hello"}]}))
    train, dev = split(
        ["hello", "hello friend"] + [str(i) for i in range(20)], [1] * 12 + [2] * 10, source, 42
    )
    assert (0 in dev) == (1 in dev)
    assert not set(train).intersection(dev)


def test_benchmark_inventory():
    items = list(tasks())
    assert len(items) == 500
    assert sum(item[2] is None for item in items) == 150
