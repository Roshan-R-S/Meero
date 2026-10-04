from backend.orchestrator.ai_orchestrator import AIOrchestrator
from core.document_retrieval import LocalDocumentRetriever
from core.fact_store import FactStore


def test_fact_store_is_session_scoped_and_supports_correction_and_forget(tmp_path):
    store = FactStore(str(tmp_path / "facts.db"))
    store.upsert(session_id="first", key="preferred_editor", value="VS Code")
    store.upsert(session_id="second", key="preferred_editor", value="Vim")
    corrected = store.upsert(session_id="first", key="preferred_editor", value="Neovim")

    assert corrected.value == "Neovim"
    assert store.get(session_id="second", key="preferred_editor").value == "Vim"
    assert store.delete(session_id="first", key="preferred_editor") is True
    assert store.get(session_id="first", key="preferred_editor") is None


def test_local_document_retrieval_returns_only_configured_root_with_citation(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("The task runtime stores completed steps before continuing.", encoding="utf-8")
    outside = tmp_path / "outside.md"
    outside.write_text("The task runtime must not be returned from here.", encoding="utf-8")

    results = LocalDocumentRetriever([str(docs)]).search("task runtime completed", limit=3)

    assert len(results) == 1
    assert results[0].source == "guide.md"
    assert "stores completed steps" in results[0].excerpt


class _ReferenceLLM:
    def __init__(self):
        self.memory_summary = ""

    def generate_response(self, _query, **kwargs):
        self.memory_summary = kwargs["memory_summary"]
        return "The runtime records successful steps before it continues."


def test_fallback_includes_local_source_citation(monkeypatch):
    monkeypatch.setattr("config.USE_NEURAL_NET", False)
    monkeypatch.setattr("config.USE_LLM", True)
    llm = _ReferenceLLM()

    outcome = AIOrchestrator().execute(
        "Explain the task runtime",
        llm=llm,
        memory_summary_fn=lambda: "Session preference: concise answers.",
        knowledge_context_fn=lambda _query: "[guide.md] The runtime records successful steps before it continues.",
    )

    assert outcome.response.endswith("Sources: [guide.md]")
    assert "Local reference excerpts" in llm.memory_summary
