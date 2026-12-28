"""Regression tests for the Phase 3 embed_batch zip-truncation bug.

``Memory._add_to_vector_store`` (and its async counterpart) built
``embed_map = dict(zip(mem_texts, mem_embeddings_list))`` without checking
that ``embed_batch`` returned one vector per text. When the batch
under-produced, ``zip`` silently truncated the map and the extra memories
were dropped without any warning — unlike the Phase 7b entity-embedding
path, which guards the same class of mismatch.

The fix logs a warning and recovers the missing texts with individual
embeds, mirroring the existing per-text fallback branch.
"""

import json
from unittest.mock import Mock, patch

import pytest

from mem0.configs.base import MemoryConfig
from mem0.memory.main import AsyncMemory, Memory


@pytest.fixture(autouse=True)
def mock_openai():
    import os

    os.environ["OPENAI_API_KEY"] = "123"
    with patch("openai.OpenAI"):
        yield


@pytest.fixture
def memory_instance():
    with (
        patch("mem0.utils.factory.EmbedderFactory") as mock_embedder,
        patch("mem0.memory.main.VectorStoreFactory") as mock_vector_store,
        patch("mem0.utils.factory.LlmFactory") as mock_llm,
        patch("mem0.memory.telemetry.capture_event"),
    ):
        mock_embedder.create.return_value = Mock()
        mock_vector_store.create.return_value = Mock()
        mock_vector_store.create.return_value.search.return_value = []
        mock_vector_store.create.return_value.keyword_search.return_value = None
        mock_llm.create.return_value = Mock()

        config = MemoryConfig(version="v1.1")
        return Memory(config)


@pytest.fixture
def async_memory_instance():
    with (
        patch("mem0.utils.factory.EmbedderFactory") as mock_embedder,
        patch("mem0.memory.main.VectorStoreFactory") as mock_vector_store,
        patch("mem0.utils.factory.LlmFactory") as mock_llm,
        patch("mem0.memory.telemetry.capture_event"),
    ):
        mock_embedder.create.return_value = Mock()
        mock_vector_store.create.return_value = Mock()
        mock_llm.create.return_value = Mock()

        config = MemoryConfig(version="v1.1")
        return AsyncMemory(config)


def _stage_underproducing_embed_batch(memory):
    memory.embedding_model = Mock()
    memory.embedding_model.embed.return_value = [0.1, 0.2, 0.3]
    # Deliberately return 1 vector for 2 texts (the failure mode Phase 7b guards against).
    memory.embedding_model.embed_batch.return_value = [[0.4, 0.5, 0.6]]

    memory.db.get_last_messages = Mock(return_value=[])
    memory.db.save_messages = Mock()
    memory.db.batch_add_history = Mock()
    memory.vector_store.search = Mock(return_value=[])
    memory.vector_store.insert = Mock()

    memory.llm.generate_response = Mock(
        return_value=json.dumps(
            {"memory": [{"text": "Likes pizza on Fridays"}, {"text": "Goes running every morning"}]}
        )
    )


def test_add_keeps_all_memories_when_embed_batch_returns_fewer_vectors(memory_instance):
    memory = memory_instance
    _stage_underproducing_embed_batch(memory)

    with patch("mem0.memory.main.extract_entities_batch", return_value=[]):
        result = memory.add(
            messages=[{"role": "user", "content": "I like pizza and I run in the mornings"}],
            user_id="test_user",
            infer=True,
        )

    memories = [item["memory"] for item in result["results"]]
    assert len(memories) == 2
    assert "Likes pizza on Fridays" in memories
    assert "Goes running every morning" in memories


@pytest.mark.asyncio
async def test_async_add_keeps_all_memories_when_embed_batch_returns_fewer_vectors(async_memory_instance):
    memory = async_memory_instance
    _stage_underproducing_embed_batch(memory)

    with patch("mem0.memory.main.extract_entities_batch", return_value=[]):
        result = await memory.add(
            messages=[{"role": "user", "content": "I like pizza and I run in the mornings"}],
            user_id="test_user",
            infer=True,
        )

    memories = [item["memory"] for item in result["results"]]
    assert len(memories) == 2
    assert "Likes pizza on Fridays" in memories
    assert "Goes running every morning" in memories
