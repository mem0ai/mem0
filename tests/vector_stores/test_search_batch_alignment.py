from functools import partial
from unittest.mock import Mock

import pytest
from qdrant_client import models
from qdrant_client.http.models import QueryResponse

from mem0.vector_stores.base import VectorStoreBase
from mem0.vector_stores.qdrant import Qdrant


@pytest.fixture(params=["sequential", "native"])
def store_and_search(request):
    store = Qdrant.__new__(Qdrant)
    store.collection_name = "memories"
    store.client = Mock()
    store.client.query_batch_points.return_value = []
    store.client.query_points.return_value = QueryResponse(points=[])
    search = partial(VectorStoreBase.search_batch, store) if request.param == "sequential" else store.search_batch
    return store, search


@pytest.mark.parametrize(
    ("queries", "vectors"),
    [
        (["first"], []),
        ([], [[0.1, 0.2]]),
        (["first", "second"], [[0.1, 0.2]]),
        (["first"], [[0.1, 0.2], [0.3, 0.4]]),
    ],
)
def test_misaligned_batch_is_rejected_before_backend_queries(store_and_search, queries, vectors):
    store, search = store_and_search

    with pytest.raises(ValueError, match="same length"):
        search(queries, vectors)

    assert store.client.mock_calls == []


def test_aligned_batch_preserves_result_order(store_and_search):
    store, search = store_and_search
    points = [models.ScoredPoint(id=i, version=1, score=0.9, payload={"data": str(i)}) for i in range(2)]
    responses = [QueryResponse(points=[point]) for point in points]
    store.client.query_batch_points.return_value = responses
    store.client.query_points.side_effect = responses

    results = search(["first", "second"], [[0.1, 0.2], [0.3, 0.4]], top_k=1, filters={"user_id": "alice"})

    assert [[point.id for point in row] for row in results] == [[0], [1]]


def test_empty_aligned_batch_returns_no_results(store_and_search):
    _, search = store_and_search

    assert search([], []) == []


def test_native_failure_still_falls_back_for_aligned_inputs():
    store = Qdrant.__new__(Qdrant)
    store.collection_name = "memories"
    store.client = Mock()
    store.client.query_batch_points.side_effect = RuntimeError("batch API unavailable")
    store.client.query_points.side_effect = [
        QueryResponse(points=[models.ScoredPoint(id=i, version=1, score=0.9)]) for i in range(2)
    ]

    results = store.search_batch(["first", "second"], [[0.1, 0.2], [0.3, 0.4]])

    assert [[point.id for point in row] for row in results] == [[0], [1]]
