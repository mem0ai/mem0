"""Regression tests for #8021: compound filters with Langchain-backed Chroma."""

import sys
import types
from types import SimpleNamespace

import pytest

from mem0.vector_stores.langchain import Langchain


def _make_chroma_client():
    """A LangChain Chroma-shaped client enforcing Chroma's single-root where rule."""
    module = types.ModuleType("langchain_chroma.vectorstores")
    sys.modules.setdefault("langchain_chroma", types.ModuleType("langchain_chroma"))
    sys.modules["langchain_chroma.vectorstores"] = module

    class ChromaLike:
        def __init__(self):
            self.seen_filters = []
            self.collection = SimpleNamespace(get=self._collection_get)

        def _validate_where(self, where):
            self.seen_filters.append(where)
            if where is not None and len(where) > 1 and not any(
                key.startswith("$") for key in where
            ):
                raise ValueError(
                    f"Expected where to have exactly one operator, got {where} in query."
                )

        def similarity_search_by_vector_with_relevance_scores(
            self, embedding, k=5, filter=None
        ):
            self._validate_where(filter)
            return [
                (
                    SimpleNamespace(id="m1", metadata={"user_id": "alice"}),
                    0.1,
                )
            ]

        def _collection_get(self, where=None, limit=None):
            self._validate_where(where)
            return {
                "ids": ["m1"],
                "embeddings": None,
                "documents": ["Likes tea"],
                "metadatas": [{"user_id": "alice", "agent_id": "planner"}],
            }

    ChromaLike.__module__ = module.__name__
    module.ChromaLike = ChromaLike
    return ChromaLike()


def _make_non_chroma_client():
    module = types.ModuleType("langchain_community.vectorstores.fake")
    sys.modules[module.__name__] = module

    class GenericLike:
        def __init__(self):
            self.seen_filters = []

        def similarity_search_by_vector_with_relevance_scores(
            self, embedding, k=5, filter=None
        ):
            self.seen_filters.append(filter)
            return [
                (
                    SimpleNamespace(id="m1", metadata={"user_id": "alice"}),
                    0.1,
                )
            ]

    GenericLike.__module__ = module.__name__
    module.GenericLike = GenericLike
    return GenericLike()


def test_search_wraps_compound_chroma_filters_in_and():
    client = _make_chroma_client()
    store = Langchain(client=client)
    results = store.search(
        "hi",
        [[0.1, 0.2]],
        filters={"user_id": "alice", "agent_id": "planner", "run_id": "run-a"},
    )
    assert [r.id for r in results] == ["m1"]
    assert client.seen_filters == [
        {
            "$and": [
                {"user_id": "alice"},
                {"agent_id": "planner"},
                {"run_id": "run-a"},
            ]
        }
    ]


def test_search_keeps_single_filter_unchanged():
    client = _make_chroma_client()
    store = Langchain(client=client)
    store.search("hi", [[0.1, 0.2]], filters={"user_id": "alice"})
    assert client.seen_filters == [{"user_id": "alice"}]


def test_search_preserves_existing_logical_operator():
    client = _make_chroma_client()
    store = Langchain(client=client)
    expr = {"$or": [{"user_id": "alice"}, {"user_id": "bob"}]}
    store.search("hi", [[0.1, 0.2]], filters=expr)
    assert client.seen_filters == [expr]


def test_search_does_not_wrap_non_chroma_clients():
    client = _make_non_chroma_client()
    store = Langchain(client=client)
    filters = {"user_id": "alice", "agent_id": "planner"}
    store.search("hi", [[0.1, 0.2]], filters=filters)
    assert client.seen_filters == [filters]


def test_list_wraps_compound_chroma_filters_in_and():
    client = _make_chroma_client()
    store = Langchain(client=client)
    client._collection = client.collection
    rows = store.list(filters={"user_id": "alice", "agent_id": "planner"}, top_k=10)
    assert len(rows) == 1
    assert client.seen_filters == [
        {"$and": [{"user_id": "alice"}, {"agent_id": "planner"}]}
    ]
