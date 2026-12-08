from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event, Lock
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("pymilvus")

from mem0.configs.vector_stores.milvus import MetricType
from mem0.vector_stores.milvus import MilvusDB


def make_store():
    with patch("mem0.vector_stores.milvus.MilvusClient"), patch.object(MilvusDB, "create_col"):
        store = MilvusDB("http://localhost:19530", "", "concurrency", 2, MetricType.L2, "")
    store.client = Mock()
    return store


@pytest.mark.parametrize("bm25", [False, True])
def test_partial_update_preserves_concurrent_vector_update(bm25):
    store = make_store()
    store._has_bm25_schema = bm25
    row = {"id": "memory", "vectors": [1.0, 0.0], "metadata": {"data": "original"}}
    guard = Lock()
    read = Event()
    attempted = Event()
    finished = Event()

    def get(**kwargs):
        with guard:
            snapshot = deepcopy(row)
        read.set()
        assert attempted.wait(5)
        finished.wait(0.3)
        return [snapshot]

    def upsert(*, data, **kwargs):
        with guard:
            row.update(deepcopy(data))

    store.client.get.side_effect = get
    store.client.upsert.side_effect = upsert

    def full():
        assert read.wait(5)
        attempted.set()
        try:
            store.update("memory", vector=[0.0, 1.0], payload={"data": "changed"})
        finally:
            finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        partial = pool.submit(store.update, "memory", payload={"label": "new"})
        complete = pool.submit(full)
        partial.result(10)
        complete.result(10)

    assert row["vectors"] == [0.0, 1.0]
    assert row["metadata"] == {"data": "changed"}
    if bm25:
        assert row["text"] == "changed"


def test_failed_update_releases_lock():
    store = make_store()
    store.client.get.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        store.update("memory", payload={"label": "new"})
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(store.update, "memory", [0.0, 1.0], {"data": "changed"}).result(5)
    store.client.upsert.assert_called_once()


def test_different_ids_do_not_block_each_other():
    store = make_store()
    entered = Event()
    second_done = Event()

    def get(*, ids, **kwargs):
        if ids == "first":
            entered.set()
            assert second_done.wait(5)
        return [{"vectors": [1.0, 0.0], "metadata": {}}]

    store.client.get.side_effect = get

    def second():
        assert entered.wait(5)
        try:
            store.update("second", payload={"data": "new"})
        finally:
            second_done.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.update, "first", payload={"data": "new"})
        other = pool.submit(second)
        first.result(10)
        other.result(10)
    assert store.client.upsert.call_count == 2
