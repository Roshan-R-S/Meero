import sqlite3

from core import memory_store


def test_append_prunes_old_turns_into_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(memory_store, "DB_PATH", str(tmp_path / "conversation.db"))

    for index in range(5):
        memory_store.append(f"q{index}", f"a{index}", max_interactions=3)

    assert memory_store.last(10) == [("q2", "a2"), ("q3", "a3"), ("q4", "a4")]
    summary = memory_store.get_summary()
    assert "q0" in summary
    assert "q1" in summary
    assert "q4" not in summary


def test_summarize_turns_caps_summary_length():
    summary = memory_store.summarize_turns(
        [("question", "answer")],
        existing_summary="x" * 100,
        max_chars=40,
    )

    assert len(summary) <= 40
    assert "answer" in summary


def test_history_and_summaries_are_session_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(memory_store, "DB_PATH", str(tmp_path / "session-conversation.db"))

    memory_store.append("private one", "answer one", session_id="session-a")
    memory_store.append("private two", "answer two", session_id="session-b")
    memory_store.update_summary("summary a", session_id="session-a")
    memory_store.update_summary("summary b", session_id="session-b")

    assert memory_store.last(session_id="session-a") == [("private one", "answer one")]
    exported_b = memory_store.export(session_id="session-b")["history"]
    assert [(row["query"], row["response"]) for row in exported_b] == [
        ("private two", "answer two")
    ]
    assert memory_store.get_summary(session_id="session-a") == "summary a"
    assert memory_store.get_summary(session_id="session-b") == "summary b"


def test_legacy_database_migrates_before_session_index(monkeypatch, tmp_path):
    db_path = tmp_path / "legacy-conversation.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, query TEXT, response TEXT, ts DATETIME)"
        )
        conn.execute(
            "INSERT INTO history (query, response, ts) VALUES ('old query', 'old response', CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "CREATE TABLE memory_summary (id INTEGER PRIMARY KEY CHECK (id = 1), summary TEXT NOT NULL, updated_at DATETIME)"
        )
        conn.execute(
            "INSERT INTO memory_summary (id, summary, updated_at) VALUES (1, 'old summary', CURRENT_TIMESTAMP)"
        )

    monkeypatch.setattr(memory_store, "DB_PATH", str(db_path))
    memory_store._initialized_dbs.discard(str(db_path))
    memory_store.append("new query", "new response", session_id="default")

    assert memory_store.last(10, session_id="default") == [
        ("old query", "old response"),
        ("new query", "new response"),
    ]
    assert memory_store.get_summary(session_id="default") == "old summary"
    with sqlite3.connect(db_path) as conn:
        assert "session_id" in {row[1] for row in conn.execute("PRAGMA table_info(history)")}
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
