"""Regression tests for ``delete_all`` vs the vector store ``list()`` return format.

``Memory.delete_all`` (and ``AsyncMemory.delete_all``) indexed the raw
``list()`` result directly (``list(...)[0]``), assuming the nested
``[[rows]]`` / ``(rows, offset)`` shapes. Meanwhile ``_get_all_from_vector_store``
and the shared ``_vector_store_list_rows`` helper tolerate three shapes:
nested list, tuple, and flat list.

Databricks' ``list()`` returns a bare flat ``[]`` on its error path
(``mem0/vector_stores/databricks.py``), which crashes sync ``delete_all``
with ``IndexError``; a flat non-empty list makes ``delete_all`` treat a
single OutputData row as the batch and crash with ``TypeError``. The fix
routes both loops through ``_vector_store_list_rows`` so every shape
``get_all`` already accepts is handled.
"""

from types import SimpleNamespace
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


def test_delete_all_survives_flat_empty_list(memory_instance):
    """A store whose list() returns a bare [] (Databricks error path) must not crash delete_all."""
    memory = memory_instance
    memory.vector_store.list = Mock(return_value=[])  # flat empty list, not [[]]
    memory.vector_store.get = Mock()
    memory.vector_store.delete = Mock()

    result = memory.delete_all(user_id="u1")

    assert result == {"message": "Memories deleted successfully!"}
    memory.vector_store.delete.assert_not_called()


def test_delete_all_deletes_every_row_of_a_flat_list(memory_instance):
    """A store returning a flat list of rows must still delete all of them."""
    memory = memory_instance
    rows = [
        SimpleNamespace(id="mem-1", payload={"data": "one", "user_id": "u1"}),
        SimpleNamespace(id="mem-2", payload={"data": "two", "user_id": "u1"}),
    ]
    memory.vector_store.list = Mock(return_value=rows)  # flat non-empty list
    memory.vector_store.get = Mock(
        side_effect=lambda vector_id: next(r for r in rows if r.id == vector_id)
    )
    memory.vector_store.delete = Mock()

    result = memory.delete_all(user_id="u1")

    assert result == {"message": "Memories deleted successfully!"}
    deleted_ids = {call.kwargs["vector_id"] for call in memory.vector_store.delete.call_args_list}
    assert deleted_ids == {"mem-1", "mem-2"}


@pytest.mark.asyncio
async def test_async_delete_all_survives_flat_empty_list(async_memory_instance):
    memory = async_memory_instance
    memory.vector_store.list = Mock(return_value=[])  # flat empty list, not [[]]
    memory.vector_store.get = Mock()
    memory.vector_store.delete = Mock()

    result = await memory.delete_all(user_id="u1")

    assert result == {"message": "Memories deleted successfully!"}
    memory.vector_store.delete.assert_not_called()


@pytest.mark.asyncio
async def test_async_delete_all_deletes_every_row_of_a_flat_list(async_memory_instance):
    memory = async_memory_instance
    rows = [
        SimpleNamespace(id="mem-1", payload={"data": "one", "user_id": "u1"}),
        SimpleNamespace(id="mem-2", payload={"data": "two", "user_id": "u1"}),
    ]
    memory.vector_store.list = Mock(return_value=rows)  # flat non-empty list
    memory.vector_store.get = Mock(
        side_effect=lambda vector_id: next(r for r in rows if r.id == vector_id)
    )
    memory.vector_store.delete = Mock()

    result = await memory.delete_all(user_id="u1")

    assert result == {"message": "Memories deleted successfully!"}
    deleted_ids = {call.kwargs["vector_id"] for call in memory.vector_store.delete.call_args_list}
    assert deleted_ids == {"mem-1", "mem-2"}
