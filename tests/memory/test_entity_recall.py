"""Exercise entity recall against real, dense-only Qdrant collections."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from qdrant_client import QdrantClient, models

from mem0 import AsyncMemory, Memory
from mem0.vector_stores.qdrant import Qdrant


@pytest.fixture(params=[Memory, AsyncMemory])
def memory(request, monkeypatch):
    client = QdrantClient(":memory:")
    for name in ("memories", "entities"):
        client.create_collection(name, vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE))

    # Keep the embedding and NLP inputs deterministic without downloading models.
    monkeypatch.setattr("mem0.memory.main.extract_entities", lambda query: [("PERSON", "Alice")])
    monkeypatch.setattr("mem0.memory.main.lemmatize_for_bm25", str.lower)
    mem = request.param.__new__(request.param)
    mem.api_version = "v1.1"
    mem.embedding_model = Mock()
    mem.embedding_model.embed.return_value = [1.0, 0.0]
    mem.embedding_model.embed_batch.return_value = [[1.0, 0.0]]
    mem.vector_store = Qdrant("memories", 2, client=client)
    mem._entity_store = Qdrant("entities", 2, client=client)
    yield mem
    client.close()


async def search(memory, **kwargs):
    result = memory.search("Alice", explain=True, **kwargs)
    if isinstance(memory, AsyncMemory):
        result = await result
    return result["results"]


@pytest.mark.asyncio
async def test_entity_link_outside_semantic_pool_can_win_top_k(memory):
    # All 60 semantic candidates beat the linked memory on cosine similarity alone.
    target = str(uuid4())
    memory.vector_store.insert(
        vectors=[[0.3, 1.0]] * 60 + [[0.05, 1.0]],
        ids=[str(uuid4()) for _ in range(60)] + [target],
        payloads=[{"user_id": "u", "data": "unrelated"}] * 60 + [{"user_id": "u", "data": "Alice likes tea"}],
    )
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]], ids=[str(uuid4())], payloads=[{"user_id": "u", "linked_memory_ids": [target]}]
    )

    results = await search(memory, filters={"user_id": "u"}, top_k=1, threshold=0.1)
    assert [hit["id"] for hit in results] == [target]
    details = results[0]["score_details"]
    assert 0 < details["semantic_score"] < 0.1
    assert details["entity_boost"] == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_entity_links_respect_filters_and_expiration(memory, mocker):
    ids = [str(uuid4()) for _ in range(4)]
    memory.vector_store.insert(
        vectors=[[0.0, 1.0]] * 4,
        ids=ids,
        payloads=[
            {"user_id": "u", "data": "current", "topic": "work"},
            {"user_id": "u", "data": "expired", "topic": "work", "expiration_date": "2000-01-01"},
            {"user_id": "other", "data": "wrong user", "topic": "work"},
            {"user_id": "u", "data": "wrong topic", "topic": "personal"},
        ],
    )
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]],
        ids=[str(uuid4())],
        payloads=[{"user_id": "u", "linked_memory_ids": ids + [str(uuid4())]}],
    )
    filters = {"user_id": "u", "OR": [{"topic": "work"}, {"topic": "travel"}]}
    queries = mocker.spy(memory.vector_store.client, "query_points")
    results = await search(memory, filters=filters)
    assert [hit["id"] for hit in results] == [ids[0]]
    assert queries.call_count == 3  # One extra query for all missing IDs, including a stale link.
    results = await search(memory, filters=filters, show_expired=True)
    assert sorted(hit["id"] for hit in results) == sorted(ids[:2])


@pytest.mark.asyncio
async def test_no_extra_query_when_linked_memory_is_already_present(memory, mocker):
    target = str(uuid4())
    memory.vector_store.insert(
        vectors=[[1.0, 0.0]], ids=[target], payloads=[{"user_id": "u", "data": "Alice likes tea"}]
    )
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]], ids=[str(uuid4())], payloads=[{"user_id": "u", "linked_memory_ids": [target]}]
    )
    queries = mocker.spy(memory.vector_store.client, "query_points")
    results = await search(memory, filters={"user_id": "u"})
    assert [hit["id"] for hit in results] == [target]
    assert results[0]["score_details"]["entity_boost"] == pytest.approx(0.5)
    assert queries.call_count == 2  # One semantic query and one entity query on the shared client.
