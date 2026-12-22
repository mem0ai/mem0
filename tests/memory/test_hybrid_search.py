"""Regression coverage for #5742 using the public search APIs and local Qdrant."""

import inspect
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest

from mem0 import AsyncMemory, Memory


@pytest.fixture(params=[Memory, AsyncMemory])
def memory(request, tmp_path, mocker):
    client = request.param.from_config(
        {
            "vector_store": {
                "provider": "qdrant",
                "config": {"path": str(tmp_path / "db"), "collection_name": "hybrid", "embedding_model_dims": 2},
            },
            "history_db_path": str(tmp_path / "history.db"),
            "embedder": {"provider": "openai", "config": {"api_key": "offline", "embedding_dims": 2}},
            "llm": {"provider": "openai", "config": {"api_key": "offline"}},
        }
    )
    mocker.patch.object(
        client.embedding_model.client.embeddings,
        "create",
        return_value=SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[1.0, 0.0])]),
    )
    mocker.patch("mem0.memory.main.extract_entities", return_value=[("PERSON", "Alice")])
    mocker.patch("mem0.utils.spacy_models.get_nlp_lemma", return_value=None)
    client.vector_store._bm25_encoder = client.entity_store._bm25_encoder = False
    yield client
    client.vector_store.client.close()
    client.close()


async def search(memory, **options):
    result = memory.search("zirconium", explain=True, **options)
    if inspect.isawaitable(result):
        result = await result
    return result["results"]


@pytest.mark.asyncio
async def test_hybrid_candidates_across_dense_cutoff(memory, mocker):
    # The target is outside the first 60 dense hits and below the semantic
    # threshold even when a larger search window includes it.
    store = memory.vector_store
    scope = {"user_id": "u"}
    ids = [str(uuid4()) for _ in range(62)]
    keyword_id, entity_id = ids[-2:]
    encoder = mocker.Mock()
    encoder.embed.side_effect = lambda texts: [
        SimpleNamespace(indices=np.array([int("zirconium" in text)]), values=np.array([3.0])) for text in texts
    ]
    store._bm25_encoder = encoder
    store.insert(
        vectors=[[0.2, 0.98]] * 60 + [[0.05, 1.0]] * 2,
        ids=ids,
        payloads=[dict(scope, data="filler")] * 60 + [dict(scope, data="zirconium"), dict(scope, data="linked")],
    )
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]],
        ids=[str(uuid4())],
        payloads=[dict(scope, data="Alice", linked_memory_ids=[entity_id, keyword_id])],
    )
    scroll = mocker.spy(store.client, "scroll")
    for k in (15, 16):
        hits = await search(memory, filters=scope, top_k=k)
        assert [hit["id"] for hit in hits[:2]] == [keyword_id, entity_id]
        assert len({hit["id"] for hit in hits}) == k
        assert hits[0]["score_details"]["bm25_score"] > 0.5
        assert hits[1]["score_details"]["entity_boost"] > 0.4
        assert hits[1]["score_details"]["semantic_score"] == pytest.approx(0 if k == 15 else 0.05, abs=0.001)
    assert scroll.call_count == 1
    assert scroll.call_args.kwargs["limit"] == 1
    hits = await search(memory, filters=scope, threshold=0.9, top_k=15)
    assert [hit["id"] for hit in hits] == [keyword_id]
    assert scroll.call_count == 1


@pytest.mark.asyncio
async def test_entity_rescue_respects_scope_metadata_expiry_and_missing_ids(memory):
    rows = [
        dict(user_id="u", priority=3, data="eligible"),
        dict(user_id="other", priority=3, data="wrong user"),
        dict(user_id="u", priority=9, data="wrong priority"),
        dict(user_id="u", priority=3, data="expired", expiration_date="2000-01-01"),
    ]
    ids = [str(uuid4()) for _ in rows]
    memory.vector_store.insert(vectors=[[0.0, 1.0]] * len(rows), ids=ids, payloads=rows)
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]],
        ids=[str(uuid4())],
        payloads=[dict(user_id="u", data="Alice", linked_memory_ids=ids + [str(uuid4())])],
    )
    # Leave the eligible memories outside the semantic window.
    memory.vector_store.insert(
        vectors=[[0.2, 0.98]] * 60,
        ids=[str(uuid4()) for _ in range(60)],
        payloads=[dict(user_id="u", priority=3, data="filler")] * 60,
    )
    filters = {"user_id": "u", "priority": {"gte": 2, "lte": 4}}
    hits = await search(memory, filters=filters, top_k=5, threshold=0.3)
    assert [hit["memory"] for hit in hits] == ["eligible"]
    hits = await search(memory, filters=filters, top_k=5, threshold=0.3, show_expired=True)
    assert {hit["memory"] for hit in hits} == {"eligible", "expired"}


@pytest.mark.asyncio
async def test_entity_budget_excludes_known_ids_and_preserves_hits_on_failure(memory, mocker):
    store = memory.vector_store
    scope = {"user_id": "u"}
    mocker.patch.object(
        store, "search", return_value=[{"id": "known", "payload": dict(scope, data="known"), "score": 0.4}]
    )
    mocker.patch.object(
        store, "keyword_search", return_value=[{"id": "kw", "payload": dict(scope, data="kw"), "score": 10}]
    )
    boosts = {f"{i:03}": 0.3 for i in reversed(range(450))}
    boosts.update(known=0.5, kw=0.5, strong=0.4)
    method = "_compute_entity_boosts_async" if isinstance(memory, AsyncMemory) else "_compute_entity_boosts"
    mocker.patch.object(memory, method, return_value=boosts)
    batch = mocker.patch.object(store, "get_by_ids", side_effect=TimeoutError)
    get = mocker.spy(store, "get")

    hits = await search(memory, filters=scope, top_k=100)
    assert [hit["id"] for hit in hits] == ["kw", "known"]
    batch.assert_called_once_with(["strong"] + [f"{i:03}" for i in range(399)], filters=scope)
    get.assert_not_called()


@pytest.mark.asyncio
async def test_single_id_fallback_is_bounded_and_fails_closed(memory, mocker):
    store = memory.vector_store
    mocker.patch.object(store, "get_by_ids", None)
    ids = [str(i) for i in range(70)]
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]], ids=[str(uuid4())], payloads=[dict(user_id="u", data="Alice", linked_memory_ids=ids)]
    )

    def get(vector_id):
        if vector_id == "0":
            raise TimeoutError
        if vector_id == "1":
            return None
        return {"id": vector_id, "payload": dict(data="linked", user_id="other" if vector_id == "2" else "u", tier=1)}

    lookup = mocker.patch.object(store, "get", side_effect=get)
    assert await search(memory, filters={"user_id": "u", "tier": {"gte": 1}}, threshold=0.01) == []
    lookup.assert_not_called()
    for top_k, expected_reads in [(6, 6), (100, 60)]:
        lookup.reset_mock()
        results = await search(memory, filters={"user_id": "u", "tier": 1}, top_k=top_k, threshold=0.01)
        selected = sorted(ids)[:expected_reads]
        assert [result["id"] for result in results] == [
            memory_id for memory_id in selected if memory_id not in {"0", "1", "2"}
        ]
        assert lookup.call_count == expected_reads


@pytest.mark.asyncio
async def test_fallback_limits_concurrent_reads_and_preserves_tie_order(memory, mocker):
    store = memory.vector_store
    mocker.patch.object(store, "get_by_ids", None)
    ids = list("abcdefgh")
    memory.entity_store.insert(
        vectors=[[1.0, 0.0]],
        ids=[str(uuid4())],
        payloads=[dict(user_id="u", data="Alice", linked_memory_ids=ids[::-1])],
    )

    # Hold four reads open together, then let d finish before a. Timeouts only guard against deadlock.
    first_four = threading.Barrier(4, timeout=5)
    lock = threading.Lock()
    d_finished = threading.Event()
    active = peak = 0

    def get(vector_id):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            if vector_id in ids[:4]:
                first_four.wait()
            if vector_id == "a" and not d_finished.wait(timeout=5):
                raise TimeoutError("Expected d to finish before a")
            if vector_id == "b":
                raise TimeoutError("Simulated read failure")
            return {"id": vector_id, "payload": dict(user_id="u", data=vector_id)}
        finally:
            with lock:
                active -= 1
            if vector_id == "d":
                d_finished.set()

    # An oversized pool can still exhibit a peak of four if the OS delays the fifth worker.
    executor = mocker.spy(ThreadPoolExecutor, "__init__")
    lookup = mocker.patch.object(store, "get", side_effect=get)
    results = await search(memory, filters={"user_id": "u"}, top_k=len(ids))
    assert executor.call_args.kwargs["max_workers"] == 4
    assert peak == 4
    assert lookup.call_count == len(ids)
    assert [result["id"] for result in results] == list("acdefgh")


@pytest.mark.asyncio
async def test_nonfinite_similarity_does_not_override_valid_search_signals(memory, mocker):
    scope = {"user_id": "u"}
    mocker.patch.object(
        memory.vector_store,
        "search",
        return_value=[
            SimpleNamespace(id="known", payload=dict(scope, data="known"), score=0.2),
            SimpleNamespace(id="bad", payload=dict(scope, data="bad"), score=float("nan")),
        ],
    )
    mocker.patch.object(
        memory.entity_store,
        "search",
        return_value=[
            SimpleNamespace(score=score, payload={"linked_memory_ids": ["known", "missing"]})
            for score in (float("inf"), float("nan"))
        ]
        + [SimpleNamespace(score=0.8, payload={"linked_memory_ids": ["known"]})],
    )
    batch = mocker.spy(memory.vector_store, "get_by_ids")

    results = await search(memory, filters=scope)
    assert [result["id"] for result in results] == ["known"]
    assert results[0]["score_details"]["entity_boost"] == pytest.approx(0.4)
    batch.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(("actual", "expected"), [(True, 1), (0, False), (False, 0.0), (1.0, True)])
async def test_point_reads_distinguish_boolean_and_numeric_metadata(memory, mocker, actual, expected):
    scope = {"user_id": "u"}
    # Exercise a store with only point reads, independent of Qdrant's filter types.
    mocker.patch.object(memory.vector_store, "search", return_value=[])
    mocker.patch.object(memory.vector_store, "keyword_search", return_value=None)
    mocker.patch.object(memory.vector_store, "get_by_ids", None)
    mocker.patch.object(
        memory.entity_store,
        "search",
        return_value=[SimpleNamespace(score=1, payload={"linked_memory_ids": ["wrong", "valid"]})],
    )

    def get(vector_id):
        tier = actual if vector_id == "wrong" else expected
        return {"id": vector_id, "payload": dict(scope, data=vector_id, tier=tier)}

    mocker.patch.object(memory.vector_store, "get", side_effect=get)
    results = await search(memory, filters=dict(scope, tier=expected))
    assert [result["id"] for result in results] == ["valid"]


@pytest.mark.asyncio
async def test_malformed_linked_payloads_do_not_displace_valid_memories(memory, mocker):
    scope = {"user_id": "u"}
    ids = ["blank", "invalid", "number", "valid"]
    mocker.patch.object(
        memory.entity_store, "search", return_value=[SimpleNamespace(score=1, payload={"linked_memory_ids": ids})]
    )
    mocker.patch.object(
        memory.vector_store,
        "get_by_ids",
        return_value=[
            {"id": "invalid", "payload": ["malformed"]},
            {"id": "number", "payload": dict(scope, data=123)},
            {"id": "blank", "payload": dict(scope, data="   ")},
            {"id": "valid", "payload": dict(scope, data="eligible")},
        ],
    )
    results = await search(memory, filters=scope, top_k=1)
    assert [result["memory"] for result in results] == ["eligible"]
