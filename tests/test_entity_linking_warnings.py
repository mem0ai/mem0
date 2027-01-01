import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mem0.configs.base import MemoryConfig
from mem0.memory.main import AsyncMemory, Memory


@pytest.fixture
def mock_sync_memory():
    with (
        patch("mem0.utils.factory.EmbedderFactory.create") as mock_embedder_factory,
        patch("mem0.utils.factory.VectorStoreFactory.create") as mock_vector_factory,
        patch("mem0.utils.factory.LlmFactory.create") as mock_llm_factory,
        patch("mem0.memory.storage.SQLiteManager") as mock_sqlite,
        patch("mem0.memory.main.extract_entities_batch") as mock_extract_batch,
    ):
        mock_extract_batch.return_value = [[("PROPER", "Alice")]]

        mock_embedder = MagicMock()
        mock_embedder.embed.return_value = [0.1] * 1536
        mock_embedder.embed_batch.return_value = [[0.1] * 1536]
        mock_embedder_factory.return_value = mock_embedder

        mock_vector_store = MagicMock()
        mock_vector_store.search.return_value = []
        mock_vector_store.insert.return_value = None
        mock_vector_store.keyword_search.return_value = None
        mock_vector_factory.return_value = mock_vector_store

        mock_llm = MagicMock()
        mock_llm.generate_response.return_value = json.dumps(
            {"memory": [{"text": "Alice likes Python", "event": "ADD"}]}
        )
        mock_llm_factory.return_value = mock_llm
        mock_sqlite.return_value = MagicMock()

        memory = Memory(MemoryConfig())

        mock_entity_store = MagicMock()
        mock_entity_store.search.return_value = []
        mock_entity_store.search_batch.return_value = []
        mock_entity_store.list.return_value = ([],)
        memory._entity_store = mock_entity_store

        yield memory, mock_entity_store


@pytest.fixture
def mock_async_memory():
    with (
        patch("mem0.utils.factory.EmbedderFactory.create") as mock_embedder_factory,
        patch("mem0.utils.factory.VectorStoreFactory.create") as mock_vector_factory,
        patch("mem0.utils.factory.LlmFactory.create") as mock_llm_factory,
        patch("mem0.memory.storage.SQLiteManager") as mock_sqlite,
        patch("mem0.memory.main.extract_entities_batch") as mock_extract_batch,
    ):
        mock_extract_batch.return_value = [[("PROPER", "Alice")]]

        mock_embedder = MagicMock()
        mock_embedder.embed.return_value = [0.1] * 1536
        mock_embedder.embed_batch.return_value = [[0.1] * 1536]
        mock_embedder_factory.return_value = mock_embedder

        mock_vector_store = MagicMock()
        mock_vector_store.search.return_value = []
        mock_vector_store.insert.return_value = None
        mock_vector_store.keyword_search.return_value = None
        mock_vector_factory.return_value = mock_vector_store

        mock_llm = MagicMock()
        mock_llm.generate_response = AsyncMock(
            return_value=json.dumps({"memory": [{"text": "Alice likes Python", "event": "ADD"}]})
        )
        mock_llm_factory.return_value = mock_llm
        mock_sqlite.return_value = MagicMock()

        memory = AsyncMemory(MemoryConfig())

        mock_entity_store = MagicMock()
        mock_entity_store.search.return_value = []
        mock_entity_store.search_batch.return_value = []
        mock_entity_store.list.return_value = ([],)
        memory._entity_store = mock_entity_store

        yield memory, mock_entity_store


def test_sync_entity_insert_failure_returns_warning_and_logs_error(mock_sync_memory, caplog):
    memory, mock_entity_store = mock_sync_memory
    mock_entity_store.insert.side_effect = RuntimeError("Entity store backend down")

    with caplog.at_level(logging.ERROR):
        result = memory.add([{"role": "user", "content": "Alice likes Python"}], user_id="alice")

    assert result["results"][0]["event"] == "ADD"
    assert "warnings" in result
    assert any("entity_linking_failed: Entity store backend down" in w for w in result["warnings"])
    assert any(r.levelno == logging.ERROR and "Batch entity insert failed" in r.message for r in caplog.records)


def test_sync_entity_linking_success_omits_warnings_key(mock_sync_memory):
    memory, _ = mock_sync_memory
    result = memory.add([{"role": "user", "content": "Alice likes Python"}], user_id="alice")

    assert result["results"][0]["event"] == "ADD"
    assert "warnings" not in result


def test_async_entity_insert_failure_returns_warning_and_logs_error(mock_async_memory, caplog):
    memory, mock_entity_store = mock_async_memory
    mock_entity_store.insert.side_effect = RuntimeError("Async entity store down")

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(memory.add([{"role": "user", "content": "Alice likes Python"}], user_id="alice"))

    assert result["results"][0]["event"] == "ADD"
    assert "warnings" in result
    assert any("entity_linking_failed: Async entity store down" in w for w in result["warnings"])
    assert any(r.levelno == logging.ERROR and "Batch entity insert failed (async)" in r.message for r in caplog.records)


def test_async_entity_linking_success_omits_warnings_key(mock_async_memory):
    memory, _ = mock_async_memory
    result = asyncio.run(memory.add([{"role": "user", "content": "Alice likes Python"}], user_id="alice"))

    assert result["results"][0]["event"] == "ADD"
    assert "warnings" not in result
