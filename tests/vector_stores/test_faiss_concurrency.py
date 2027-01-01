from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import pytest

pytest.importorskip("faiss")

from mem0.vector_stores.faiss import FAISS


def test_concurrent_inserts_preserve_vector_id_mapping(tmp_path):
    store = FAISS("concurrency", path=str(tmp_path), embedding_model_dims=2)
    store.path = None
    added = Event()
    attempted = Event()
    finished = Event()
    native = store.index

    class GatedIndex:
        def __getattr__(self, name):
            return getattr(native, name)

        def add(self, vectors):
            native.add(vectors)
            if vectors[0][0] == 0:
                added.set()
                assert attempted.wait(5)
                finished.wait(0.3)

    store.index = GatedIndex()

    def second():
        assert added.wait(5)
        attempted.set()
        try:
            store.insert([[10.0, 0.0]], [{"data": "B"}], ["B"])
        finally:
            finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.insert, [[0.0, 0.0]], [{"data": "A"}], ["A"])
        other = pool.submit(second)
        first.result(10)
        other.result(10)

    assert store.index.ntotal == 2
    assert store.index_to_id == {0: "A", 1: "B"}
    assert store.search("A", [0.0, 0.0], top_k=1)[0].id == "A"
    assert store.search("B", [10.0, 0.0], top_k=1)[0].id == "B"


def test_search_parses_ids_from_same_snapshot_as_scores(tmp_path):
    store = FAISS("concurrency", path=str(tmp_path), embedding_model_dims=2)
    store.path = None
    store.insert([[0.0, 0.0], [10.0, 0.0]], [{"data": "A"}, {"data": "B"}], ["A", "B"])
    searched = Event()
    attempted = Event()
    finished = Event()
    parse = store._parse_output

    def gated_parse(*args):
        searched.set()
        assert attempted.wait(5)
        finished.wait(0.3)
        return parse(*args)

    def update():
        assert searched.wait(5)
        attempted.set()
        try:
            store.update("A", vector=[100.0, 0.0], payload={"data": "A changed"})
        finally:
            finished.set()

    with patch.object(store, "_parse_output", side_effect=gated_parse):
        with ThreadPoolExecutor(max_workers=2) as pool:
            read = pool.submit(store.search, "A", [0.0, 0.0], 1)
            write = pool.submit(update)
            result = read.result(10)[0]
            write.result(10)

    assert result.id == "A"
    assert result.payload == {"data": "A"}
    assert result.score == pytest.approx(1.0)
    assert store.search("A", [0.0, 0.0], 1)[0].id == "B"
