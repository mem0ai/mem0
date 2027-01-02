import json
import sqlite3
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from mem0.configs.base import MemoryConfig
from mem0.memory.main import Memory
from mem0.memory.storage import SQLiteManager


@pytest.fixture(autouse=True)
def mock_openai():
    import os

    os.environ["OPENAI_API_KEY"] = "123"
    with patch("openai.OpenAI") as mock:
        mock.return_value = Mock()
        yield mock


class TestRecentExtractedStorage:
    def test_batch_add_history_persists_session_scope(self):
        db = SQLiteManager(":memory:")

        db.batch_add_history(
            [
                {
                    "memory_id": "m1",
                    "old_memory": None,
                    "new_memory": "User works at Volvo",
                    "event": "ADD",
                    "created_at": "2027-01-01T00:00:00",
                    "is_deleted": 0,
                    "session_scope": "user_id=sam",
                }
            ]
        )

        assert db.get_recent_extracted("user_id=sam") == ["User works at Volvo"]

    def test_recent_extracted_excludes_other_scopes_and_deletes(self):
        db = SQLiteManager(":memory:")

        db.batch_add_history(
            [
                {
                    "memory_id": "m1",
                    "old_memory": None,
                    "new_memory": "kept fact",
                    "event": "ADD",
                    "created_at": "2027-01-01T00:00:01",
                    "is_deleted": 0,
                    "session_scope": "user_id=sam",
                },
                {
                    "memory_id": "m2",
                    "old_memory": None,
                    "new_memory": "other scope fact",
                    "event": "ADD",
                    "created_at": "2027-01-01T00:00:02",
                    "is_deleted": 0,
                    "session_scope": "user_id=kim",
                },
                {
                    "memory_id": "m3",
                    "old_memory": None,
                    "new_memory": "deleted fact",
                    "event": "DELETE",
                    "created_at": "2027-01-01T00:00:03",
                    "is_deleted": 1,
                    "session_scope": "user_id=sam",
                },
            ]
        )

        assert db.get_recent_extracted("user_id=sam") == ["kept fact"]
        assert db.get_recent_extracted("user_id=kim") == ["other scope fact"]

    def test_recent_extracted_returns_oldest_first_capped_at_limit(self):
        db = SQLiteManager(":memory:")

        records = []
        for idx in range(25):
            records.append(
                {
                    "memory_id": f"m{idx}",
                    "old_memory": None,
                    "new_memory": f"fact {idx:02d}",
                    "event": "ADD",
                    "created_at": f"2027-01-01T00:00:{idx:02d}",
                    "is_deleted": 0,
                    "session_scope": "user_id=sam",
                }
            )
        db.batch_add_history(records)

        got = db.get_recent_extracted("user_id=sam", limit=20)
        assert len(got) == 20
        # The 5 newest are kept, presented oldest-first.
        assert got[0] == "fact 05"
        assert got[-1] == "fact 24"

    def test_migration_from_legacy_schema_preserves_rows_and_adds_scope(self):
        import shutil
        import tempfile

        tmp_dir = tempfile.mkdtemp(prefix="mem0-recent-")
        db_path = str(Path(tmp_dir) / "history.db")

        conn = sqlite3.connect(db_path)
        conn.execute(
            """
            CREATE TABLE history (
                id         TEXT PRIMARY KEY,
                memory_id  TEXT,
                old_memory TEXT,
                new_memory TEXT,
                event      TEXT,
                created_at DATETIME,
                updated_at DATETIME,
                is_deleted INTEGER,
                actor_id   TEXT,
                role       TEXT
            )
        """
        )
        conn.execute(
            "INSERT INTO history (id, memory_id, old_memory, new_memory, event, created_at, is_deleted)"
            " VALUES ('h1', 'm1', NULL, 'legacy fact', 'ADD', '2027-01-01T00:00:00', 0)"
        )
        conn.commit()
        conn.close()

        db = SQLiteManager(db_path)

        cols = {row[1] for row in db.connection.execute("PRAGMA table_info(history)").fetchall()}
        assert "session_scope" in cols
        # Legacy rows have no scope, so they are invisible to scoped lookups
        # but stay in the table.
        assert db.get_recent_extracted("user_id=sam") == []
        assert db.get_history("m1")[0]["new_memory"] == "legacy fact"

        db.batch_add_history(
            [
                {
                    "memory_id": "m2",
                    "old_memory": None,
                    "new_memory": "scoped fact",
                    "event": "ADD",
                    "created_at": "2027-01-02T00:00:00",
                    "is_deleted": 0,
                    "session_scope": "user_id=sam",
                }
            ]
        )
        assert db.get_recent_extracted("user_id=sam") == ["scoped fact"]

        db.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture
def extraction_memory():
    """Memory with real SQLiteManager history; LLM/embedding/vector stubbed."""
    with (
        patch("mem0.utils.factory.EmbedderFactory") as mock_embedder,
        patch("mem0.memory.main.VectorStoreFactory") as mock_vector_store,
        patch("mem0.utils.factory.LlmFactory") as mock_llm,
        patch("mem0.memory.telemetry.capture_event"),
    ):
        embedder = Mock()
        embedder.embed.return_value = [0.1, 0.2]
        embedder.embed_batch.side_effect = lambda texts, *a: [[0.1, 0.2]] * len(texts)
        mock_embedder.create.return_value = embedder

        store = Mock()
        store.search.return_value = []
        mock_vector_store.create.return_value = store

        llm = Mock()
        mock_llm.create.return_value = llm

        import tempfile

        tmp_dir = tempfile.mkdtemp(prefix="mem0-recent-")
        config = MemoryConfig(version="v1.1", history_db_path=str(Path(tmp_dir) / "history.db"))
        memory = Memory(config)
        memory.llm = llm
        memory.embedding_model = embedder
        yield memory, llm


def _extraction_reply(text):
    return json.dumps({"memory": [{"id": "0", "text": text}]})


def _prompt_section(prompt, section):
    return prompt.split(f"## {section}\n")[1].split("\n## ")[0].strip()


class TestExtractionPromptIntegration:
    def test_second_add_shows_previously_extracted_memory(self, extraction_memory):
        memory, llm = extraction_memory

        prompts = []
        replies = iter(
            [
                _extraction_reply("User works at Volvo"),
                _extraction_reply("User enjoys good weather"),
            ]
        )

        def capture(messages, **kwargs):
            prompts.append(messages[-1]["content"])
            return next(replies)

        llm.generate_response.side_effect = capture

        memory.add(messages=[{"role": "user", "content": "I work at Volvo."}], user_id="sam")
        memory.add(messages=[{"role": "user", "content": "Nice weather today!"}], user_id="sam")

        section = _prompt_section(prompts[-1], "Recently Extracted Memories")
        assert "User works at Volvo" in section

    def test_other_scope_does_not_leak_extracted_memories(self, extraction_memory):
        memory, llm = extraction_memory
        memory.embedding_model.embed.return_value = [0.1, 0.2]
        memory.embedding_model.embed_batch.side_effect = lambda texts, *a: [[0.1, 0.2]] * len(texts)

        prompts = []
        replies = iter(
            [
                _extraction_reply("User works at Volvo"),
                _extraction_reply("Kim likes tea"),
            ]
        )

        def capture(messages, **kwargs):
            prompts.append(messages[-1]["content"])
            return next(replies)

        llm.generate_response.side_effect = capture

        memory.add(messages=[{"role": "user", "content": "I work at Volvo."}], user_id="sam")
        memory.add(messages=[{"role": "user", "content": "Hello there."}], user_id="kim")

        section = _prompt_section(prompts[-1], "Recently Extracted Memories")
        assert "User works at Volvo" not in section
