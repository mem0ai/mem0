"""Regression tests for mem0ai/mem0#8372.

Updating a memory with empty or whitespace-only text used to replace the stored
text with nothing and still report success. Such updates must be rejected, while
an omitted text (None) must keep meaning "leave the text unchanged".
"""

from unittest.mock import MagicMock, patch

import pytest

from mem0.configs.base import MemoryConfig

PATCHES = (
    "mem0.utils.factory.EmbedderFactory.create",
    "mem0.utils.factory.VectorStoreFactory.create",
    "mem0.utils.factory.LlmFactory.create",
    "mem0.memory.storage.SQLiteManager",
)

BLANK_TEXTS = ["", "   ", "\n\t "]


def _make_memory(cls_name):
    import mem0.memory.main as main

    embedder = MagicMock()
    embedder.embed.return_value = [0.1, 0.2]
    vector_store = MagicMock()
    stored = MagicMock()
    stored.id = "mem-1"
    stored.payload = {"data": "Allergic to peanuts", "hash": "abc", "created_at": "2026-01-01T00:00:00+00:00"}
    vector_store.get.return_value = stored
    with (
        patch(PATCHES[0], return_value=embedder),
        patch(PATCHES[1], return_value=vector_store),
        patch(PATCHES[2], return_value=MagicMock()),
        patch(PATCHES[3], return_value=MagicMock()),
    ):
        memory = getattr(main, cls_name)(MemoryConfig())
    return memory, vector_store


def _written_text(vector_store):
    assert vector_store.update.called
    payload = vector_store.update.call_args.kwargs.get("payload")
    if payload is None:
        payload = next(a for a in vector_store.update.call_args.args if isinstance(a, dict))
    return payload["data"]


@pytest.mark.parametrize("blank", BLANK_TEXTS)
def test_update_rejects_blank_text(blank):
    memory, vector_store = _make_memory("Memory")
    with pytest.raises(ValueError, match="empty or whitespace only"):
        memory.update(memory_id="mem-1", text=blank)
    vector_store.update.assert_not_called()


@pytest.mark.parametrize("blank", BLANK_TEXTS)
def test_update_rejects_blank_text_via_deprecated_data(blank):
    memory, vector_store = _make_memory("Memory")
    with pytest.raises(ValueError, match="empty or whitespace only"):
        memory.update(memory_id="mem-1", data=blank)
    vector_store.update.assert_not_called()


def test_update_with_text_still_writes_new_text():
    memory, vector_store = _make_memory("Memory")
    result = memory.update(memory_id="mem-1", text="Allergic to tree nuts")
    assert result == {"message": "Memory updated successfully!"}
    assert _written_text(vector_store) == "Allergic to tree nuts"


def test_update_without_text_keeps_existing_text():
    memory, vector_store = _make_memory("Memory")
    result = memory.update(memory_id="mem-1", metadata={"source": "clinic"})
    assert result == {"message": "Memory updated successfully!"}
    assert _written_text(vector_store) == "Allergic to peanuts"


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", BLANK_TEXTS)
async def test_async_update_rejects_blank_text(blank):
    memory, vector_store = _make_memory("AsyncMemory")
    with pytest.raises(ValueError, match="empty or whitespace only"):
        await memory.update(memory_id="mem-1", text=blank)
    vector_store.update.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", BLANK_TEXTS)
async def test_async_update_rejects_blank_text_via_deprecated_data(blank):
    memory, vector_store = _make_memory("AsyncMemory")
    with pytest.raises(ValueError, match="empty or whitespace only"):
        await memory.update(memory_id="mem-1", data=blank)
    vector_store.update.assert_not_called()


@pytest.mark.asyncio
async def test_async_update_with_text_still_writes_new_text():
    memory, vector_store = _make_memory("AsyncMemory")
    result = await memory.update(memory_id="mem-1", text="Allergic to tree nuts")
    assert result == {"message": "Memory updated successfully!"}
    assert _written_text(vector_store) == "Allergic to tree nuts"


@pytest.mark.asyncio
async def test_async_update_without_text_keeps_existing_text():
    memory, vector_store = _make_memory("AsyncMemory")
    result = await memory.update(memory_id="mem-1", metadata={"source": "clinic"})
    assert result == {"message": "Memory updated successfully!"}
    assert _written_text(vector_store) == "Allergic to peanuts"
