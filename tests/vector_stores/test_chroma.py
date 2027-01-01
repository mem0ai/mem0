from unittest.mock import Mock, patch

import pytest

from mem0.configs.vector_stores.chroma import ChromaDbConfig
from mem0.vector_stores.chroma import ChromaDB


@pytest.fixture
def mock_chromadb_client():
    with patch("chromadb.Client") as mock_client:
        yield mock_client


@pytest.fixture
def chromadb_instance(mock_chromadb_client):
    mock_collection = Mock()
    mock_chromadb_client.return_value.get_or_create_collection.return_value = mock_collection

    return ChromaDB(collection_name="test_collection", client=mock_chromadb_client.return_value)


def test_insert_vectors(chromadb_instance, mock_chromadb_client):
    vectors = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    payloads = [{"name": "vector1"}, {"name": "vector2"}]
    ids = ["id1", "id2"]

    chromadb_instance.insert(vectors=vectors, payloads=payloads, ids=ids)

    chromadb_instance.collection.add.assert_called_once_with(ids=ids, embeddings=vectors, metadatas=payloads)


def test_search_vectors(chromadb_instance, mock_chromadb_client):
    mock_result = {
        "ids": [["id1", "id2"]],
        "distances": [[0.1, 0.2]],
        "metadatas": [[{"name": "vector1"}, {"name": "vector2"}]],
    }
    chromadb_instance.collection.query.return_value = mock_result

    vectors = [[0.1, 0.2, 0.3]]
    results = chromadb_instance.search(query="", vectors=vectors, top_k=2)

    chromadb_instance.collection.query.assert_called_once_with(query_embeddings=vectors, where=None, n_results=2)

    assert len(results) == 2
    assert results[0].id == "id1"
    assert results[0].score == pytest.approx(1.0 / 1.1)
    assert results[0].payload == {"name": "vector1"}


def test_search_vectors_with_filters(chromadb_instance, mock_chromadb_client):
    """Test search with agent_id and run_id filters."""
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1", "user_id": "alice", "agent_id": "agent1", "run_id": "run1"}]],
    }
    chromadb_instance.collection.query.return_value = mock_result

    vectors = [[0.1, 0.2, 0.3]]
    filters = {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}
    results = chromadb_instance.search(query="", vectors=vectors, top_k=2, filters=filters)

    # Verify that _generate_where_clause was called with the filters
    expected_where = {"$and": [{"user_id": {"$eq": "alice"}}, {"agent_id": {"$eq": "agent1"}}, {"run_id": {"$eq": "run1"}}]}
    chromadb_instance.collection.query.assert_called_once_with(
        query_embeddings=vectors, where=expected_where, n_results=2
    )

    assert len(results) == 1
    assert results[0].id == "id1"
    assert results[0].payload["user_id"] == "alice"
    assert results[0].payload["agent_id"] == "agent1"
    assert results[0].payload["run_id"] == "run1"


def test_search_vectors_with_single_filter(chromadb_instance, mock_chromadb_client):
    """Test search with single filter (should not use $and)."""
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1", "user_id": "alice"}]],
    }
    chromadb_instance.collection.query.return_value = mock_result

    vectors = [[0.1, 0.2, 0.3]]
    filters = {"user_id": "alice"}
    results = chromadb_instance.search(query="", vectors=vectors, top_k=2, filters=filters)

    # Verify that single filter is passed with $eq operator
    expected_where = {"user_id": {"$eq": "alice"}}
    chromadb_instance.collection.query.assert_called_once_with(
        query_embeddings=vectors, where=expected_where, n_results=2
    )

    assert len(results) == 1
    assert results[0].payload["user_id"] == "alice"


def test_search_vectors_with_no_filters(chromadb_instance, mock_chromadb_client):
    """Test search with no filters."""
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1"}]],
    }
    chromadb_instance.collection.query.return_value = mock_result

    vectors = [[0.1, 0.2, 0.3]]
    results = chromadb_instance.search(query="", vectors=vectors, top_k=2, filters=None)

    chromadb_instance.collection.query.assert_called_once_with(
        query_embeddings=vectors, where=None, n_results=2
    )

    assert len(results) == 1


def test_delete_vector(chromadb_instance):
    vector_id = "id1"

    chromadb_instance.delete(vector_id=vector_id)

    chromadb_instance.collection.delete.assert_called_once_with(ids=[vector_id])


def test_update_vector(chromadb_instance):
    vector_id = "id1"
    new_vector = [0.7, 0.8, 0.9]
    new_payload = {"name": "updated_vector"}
    chromadb_instance.collection.get.return_value = {"ids": [vector_id], "metadatas": [new_payload]}

    assert chromadb_instance.update(vector_id=vector_id, vector=new_vector, payload=new_payload) is True

    chromadb_instance.collection.update.assert_called_once_with(
        ids=[vector_id], embeddings=[new_vector], metadatas=[new_payload]
    )


def test_update_vector_metadata_only(chromadb_instance):
    # Metadata-only update (vector=None) must not wrap None in a list.
    vector_id = "id1"
    new_payload = {"name": "updated_vector"}
    chromadb_instance.collection.get.return_value = {"ids": [vector_id], "metadatas": [new_payload]}

    assert chromadb_instance.update(vector_id=vector_id, vector=None, payload=new_payload) is True

    chromadb_instance.collection.update.assert_called_once_with(
        ids=[vector_id], embeddings=None, metadatas=[new_payload]
    )


def test_update_vector_embedding_only(chromadb_instance):
    # Vector-only update (payload=None) must not wrap None in a list.
    vector_id = "id1"
    new_vector = [0.7, 0.8, 0.9]
    chromadb_instance.collection.get.return_value = {"ids": [vector_id], "metadatas": [{}]}

    assert chromadb_instance.update(vector_id=vector_id, vector=new_vector, payload=None) is True

    chromadb_instance.collection.update.assert_called_once_with(
        ids=[vector_id], embeddings=[new_vector], metadatas=None
    )


def test_update_missing_id_returns_false_without_inserting(chromadb_instance):
    # Chroma ignores update() for an unknown id, so the read-back finds nothing.
    chromadb_instance.collection.get.return_value = {"ids": [], "metadatas": []}

    assert chromadb_instance.update(vector_id="gone", vector=[0.1, 0.2, 0.3], payload={"name": "x"}) is False

    chromadb_instance.collection.update.assert_called_once()
    chromadb_instance.collection.get.assert_called_once_with(ids=["gone"])
    chromadb_instance.collection.add.assert_not_called()
    chromadb_instance.collection.upsert.assert_not_called()


def test_update_read_back_failure_returns_none(chromadb_instance):
    # The write already landed, so a failed read-back must not surface as an update error.
    chromadb_instance.collection.get.side_effect = ConnectionError("chroma unreachable")

    assert chromadb_instance.update(vector_id="id1", vector=[0.1, 0.2, 0.3], payload={"name": "x"}) is None

    chromadb_instance.collection.update.assert_called_once()
    chromadb_instance.collection.upsert.assert_not_called()


def test_get_vector(chromadb_instance):
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1"}]],
    }
    chromadb_instance.collection.get.return_value = mock_result

    result = chromadb_instance.get(vector_id="id1")

    chromadb_instance.collection.get.assert_called_once_with(ids=["id1"])

    assert result.id == "id1"
    assert result.score == pytest.approx(1.0 / 1.1)
    assert result.payload == {"name": "vector1"}


def test_get_missing_vector_returns_none(chromadb_instance):
    # Chroma returns empty lists for an unknown id; get() must return None
    # rather than raising IndexError (parity with qdrant/pgvector/faiss).
    chromadb_instance.collection.get.return_value = {"ids": [], "metadatas": []}

    result = chromadb_instance.get(vector_id="does-not-exist")

    assert result is None


def test_list_vectors(chromadb_instance):
    mock_result = {
        "ids": [["id1", "id2"]],
        "distances": [[0.1, 0.2]],
        "metadatas": [[{"name": "vector1"}, {"name": "vector2"}]],
    }
    chromadb_instance.collection.get.return_value = mock_result

    results = chromadb_instance.list(top_k=2)

    chromadb_instance.collection.get.assert_called_once_with(where=None, limit=2)

    assert len(results[0]) == 2
    assert results[0][0].id == "id1"
    assert results[0][1].id == "id2"


def test_list_vectors_with_filters(chromadb_instance):
    """Test list with agent_id and run_id filters."""
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1", "user_id": "alice", "agent_id": "agent1", "run_id": "run1"}]],
    }
    chromadb_instance.collection.get.return_value = mock_result

    filters = {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}
    results = chromadb_instance.list(filters=filters, top_k=2)

    # Verify that _generate_where_clause was called with the filters
    expected_where = {"$and": [{"user_id": {"$eq": "alice"}}, {"agent_id": {"$eq": "agent1"}}, {"run_id": {"$eq": "run1"}}]}
    chromadb_instance.collection.get.assert_called_once_with(where=expected_where, limit=2)

    assert len(results[0]) == 1
    assert results[0][0].payload["user_id"] == "alice"
    assert results[0][0].payload["agent_id"] == "agent1"
    assert results[0][0].payload["run_id"] == "run1"


def test_list_vectors_with_single_filter(chromadb_instance):
    """Test list with single filter (should not use $and)."""
    mock_result = {
        "ids": [["id1"]],
        "distances": [[0.1]],
        "metadatas": [[{"name": "vector1", "user_id": "alice"}]],
    }
    chromadb_instance.collection.get.return_value = mock_result

    filters = {"user_id": "alice"}
    results = chromadb_instance.list(filters=filters, top_k=2)

    # Verify that single filter is passed with $eq operator
    expected_where = {"user_id": {"$eq": "alice"}}
    chromadb_instance.collection.get.assert_called_once_with(where=expected_where, limit=2)

    assert len(results[0]) == 1
    assert results[0][0].payload["user_id"] == "alice"


def test_generate_where_clause_multiple_filters():
    """Test _generate_where_clause with multiple filters."""
    filters = {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}
    result = ChromaDB._generate_where_clause(filters)
    
    # ChromaDB accepts filters in {"$and": [{"field": {"$eq": "value"}}, ...]} format
    expected = {"$and": [{"user_id": {"$eq": "alice"}}, {"agent_id": {"$eq": "agent1"}}, {"run_id": {"$eq": "run1"}}]}
    assert result == expected


def test_generate_where_clause_single_filter():
    """Test _generate_where_clause with single filter."""
    filters = {"user_id": "alice"}
    result = ChromaDB._generate_where_clause(filters)
    
    # ChromaDB accepts single filters in {"field": {"$eq": "value"}} format
    expected = {"user_id": {"$eq": "alice"}}
    assert result == expected


def test_generate_where_clause_no_filters():
    """Test _generate_where_clause with no filters returns None."""
    result = ChromaDB._generate_where_clause(None)
    assert result is None

    result = ChromaDB._generate_where_clause({})
    assert result is None


def test_generate_where_clause_all_wildcards_returns_none():
    """All-wildcard filters must return None, not {}, to avoid ChromaDB ValueError."""
    result = ChromaDB._generate_where_clause({"user_id": "*"})
    assert result is None


def test_generate_where_clause_non_string_values():
    """Test _generate_where_clause with non-string values."""
    filters = {"user_id": "alice", "count": 5, "active": True}
    result = ChromaDB._generate_where_clause(filters)
    
    # ChromaDB accepts non-string values in filters
    expected = {"$and": [{"user_id": {"$eq": "alice"}}, {"count": {"$eq": 5}}, {"active": {"$eq": True}}]}
    assert result == expected


def test_generate_where_clause_not_single_equality():
    """Test $not with a single equality condition."""
    filters = {"$not": [{"status": "archived"}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"status": {"$ne": "archived"}}


def test_generate_where_clause_not_multiple_conditions():
    """Test $not with multiple conditions (OR semantics, negated to AND)."""
    filters = {"$not": [{"status": "archived"}, {"type": "draft"}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"$and": [{"status": {"$ne": "archived"}}, {"type": {"$ne": "draft"}}]}


def test_generate_where_clause_not_with_operators():
    """Test $not negates comparison operators correctly."""
    filters = {"$not": [{"count": {"gt": 5}}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"count": {"$lte": 5}}


def test_generate_where_clause_not_in_to_nin():
    """Test $not converts 'in' to $nin."""
    filters = {"$not": [{"status": {"in": ["archived", "deleted"]}}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"status": {"$nin": ["archived", "deleted"]}}


def test_generate_where_clause_not_multi_field_condition():
    """Test $not with multi-field condition uses De Morgan's (AND -> OR)."""
    filters = {"$not": [{"status": "archived", "type": "draft"}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"$or": [{"status": {"$ne": "archived"}}, {"type": {"$ne": "draft"}}]}


def test_generate_where_clause_not_combined_with_other_filters():
    """Test $not combined with regular filters."""
    filters = {"user_id": "alice", "$not": [{"status": "archived"}]}
    result = ChromaDB._generate_where_clause(filters)
    assert result == {"$and": [{"user_id": {"$eq": "alice"}}, {"status": {"$ne": "archived"}}]}


def test_chroma_config_accepts_default_tmp_path():
    """Test that ChromaDbConfig accepts the default /tmp/chroma path."""
    config = ChromaDbConfig(path="/tmp/chroma")
    assert config.path == "/tmp/chroma"


def test_chroma_config_rejects_no_config():
    """Test that ChromaDbConfig rejects when no connection config is provided."""
    with pytest.raises(ValueError):
        ChromaDbConfig()


def test_generate_where_clause_same_field_range_keeps_both_bounds():
    """A same-field range must produce both bounds, each as its own single-operator
    clause combined with $and (ChromaDB rejects multi-operator field expressions).

    Regression test: each operator previously overwrote the previous one, so
    {"gte": 18, "lte": 65} silently degraded to {"$lte": 65} and returned rows
    the caller explicitly excluded.
    """
    result = ChromaDB._generate_where_clause({"age": {"gte": 18, "lte": 65}})
    assert result == {"$and": [{"age": {"$gte": 18}}, {"age": {"$lte": 65}}]}


def test_generate_where_clause_or_with_same_field_range():
    """Same-field ranges inside $or branches must also keep both bounds."""
    result = ChromaDB._generate_where_clause({"$or": [{"age": {"gte": 18, "lte": 65}}, {"vip": True}]})
    assert result == {
        "$or": [
            {"$and": [{"age": {"$gte": 18}}, {"age": {"$lte": 65}}]},
            {"vip": {"$eq": True}},
        ]
    }


def test_generate_where_clause_or_with_multi_field_condition():
    """Multi-field conditions inside $or must be wrapped in $and — ChromaDB
    rejects flat dicts with more than one field per level."""
    result = ChromaDB._generate_where_clause({"$or": [{"age": {"gte": 18}, "vip": True}, {"city": "sh"}]})
    assert result == {
        "$or": [
            {"$and": [{"age": {"$gte": 18}}, {"vip": {"$eq": True}}]},
            {"city": {"$eq": "sh"}},
        ]
    }


def test_generate_where_clause_not_contains_negates_instead_of_vanishing():
    """$not with contains/icontains must produce a negated clause.

    Regression test: operators missing from the negation map were silently
    dropped, which could erase the whole where clause and return unfiltered
    results. contains falls back to equality on the positive path, so its
    negation falls back to inequality.
    """
    result = ChromaDB._generate_where_clause({"$not": [{"title": {"contains": "draft"}}]})
    assert result == {"title": {"$ne": "draft"}}

    result = ChromaDB._generate_where_clause({"$not": [{"title": {"icontains": "draft"}}]})
    assert result == {"title": {"$ne": "draft"}}


def test_generate_where_clause_top_level_and():
    """Top-level $and must translate recursively rather than as a metadata field."""
    result = ChromaDB._generate_where_clause({"$and": [{"kind": "note"}, {"size": 1}]})
    assert result == {"$and": [{"kind": {"$eq": "note"}}, {"size": {"$eq": 1}}]}


def test_generate_where_clause_nested_and_inside_or():
    """Nested $and inside $or must recurse instead of emitting {'$and': {'$eq': ...}}."""
    result = ChromaDB._generate_where_clause(
        {
            "user_id": "alice",
            "$or": [{"$and": [{"kind": "note"}, {"size": 1}]}, {"kind": "task"}],
        }
    )
    assert result == {
        "$and": [
            {"user_id": {"$eq": "alice"}},
            {
                "$or": [
                    {"$and": [{"kind": {"$eq": "note"}}, {"size": {"$eq": 1}}]},
                    {"kind": {"$eq": "task"}},
                ]
            },
        ]
    }


def test_generate_where_clause_nested_or_inside_and():
    """Nested $or inside $and must recurse properly."""
    result = ChromaDB._generate_where_clause(
        {
            "$and": [
                {"user_id": "alice"},
                {"$or": [{"kind": "note"}, {"kind": "task"}]},
            ]
        }
    )
    assert result == {
        "$and": [
            {"user_id": {"$eq": "alice"}},
            {"$or": [{"kind": {"$eq": "note"}}, {"kind": {"$eq": "task"}}]},
        ]
    }


def test_generate_where_clause_not_with_nested_logical_operators():
    """$not containing $or or $and must apply De Morgan's laws recursively."""
    assert ChromaDB._generate_where_clause({"$not": [{"$or": [{"a": 1}, {"b": 2}]}]}) == {
        "$and": [{"a": {"$ne": 1}}, {"b": {"$ne": 2}}]
    }
    assert ChromaDB._generate_where_clause({"$not": [{"$and": [{"a": 1}, {"b": 2}]}]}) == {
        "$or": [{"a": {"$ne": 1}}, {"b": {"$ne": 2}}]
    }
    assert ChromaDB._generate_where_clause({"$not": [{"age": {"gte": 18, "lte": 65}}]}) == {
        "$or": [{"age": {"$lt": 18}}, {"age": {"$gt": 65}}]
    }


def test_generate_where_clause_or_with_wildcard_branch():
    """An $or containing a wildcard-only branch must not narrow the filter to the other branches."""
    assert ChromaDB._generate_where_clause({"user_id": "alice", "$or": [{"agent_id": "*"}, {"category": "work"}]}) == {
        "user_id": {"$eq": "alice"}
    }
    assert ChromaDB._generate_where_clause({"$or": [{"agent_id": "*"}, {"category": "work"}]}) is None


def test_process_metadata_filters_nested_logical_operators_to_chroma():
    """Documented uppercase AND/OR/NOT nested filters must translate through _process_metadata_filters."""
    from mem0.memory.main import Memory

    memory = Memory.__new__(Memory)
    processed = memory._process_metadata_filters(
        {
            "user_id": "alice",
            "OR": [{"AND": [{"kind": "note"}, {"size": 1}]}, {"kind": "task"}],
        }
    )
    assert processed == {
        "user_id": "alice",
        "$or": [{"kind": "note", "size": 1}, {"kind": "task"}],
    }
    assert ChromaDB._generate_where_clause(processed) == {
        "$and": [
            {"user_id": {"$eq": "alice"}},
            {
                "$or": [
                    {"$and": [{"kind": {"$eq": "note"}}, {"size": {"$eq": 1}}]},
                    {"kind": {"$eq": "task"}},
                ]
            },
        ]
    }
