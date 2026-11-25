from unittest.mock import MagicMock, patch

import pytest
from pymongo.errors import PyMongoError

from mem0.vector_stores.mongodb import MongoDB


@pytest.fixture
@patch("mem0.vector_stores.mongodb.MongoClient")
def mongo_vector_fixture(mock_mongo_client):
    mock_client = mock_mongo_client.return_value
    mock_db = mock_client["test_db"]
    mock_collection = mock_db["test_collection"]
    mock_collection.list_search_indexes.return_value = []
    mock_collection.aggregate.return_value = []
    mock_collection.find_one.return_value = None
    
    # Create a proper mock cursor
    mock_cursor = MagicMock()
    mock_cursor.limit.return_value = mock_cursor
    mock_collection.find.return_value = mock_cursor
    
    mock_db.list_collection_names.return_value = []

    mongo_vector = MongoDB(
        db_name="test_db",
        collection_name="test_collection",
        embedding_model_dims=1536,
        mongo_uri="mongodb://username:password@localhost:27017",
    )
    return mongo_vector, mock_collection, mock_db


def test_initalize_create_col(mongo_vector_fixture):
    mongo_vector, mock_collection, mock_db = mongo_vector_fixture
    assert mongo_vector.collection_name == "test_collection"
    assert mongo_vector.embedding_model_dims == 1536
    assert mongo_vector.db_name == "test_db"

    # Verify create_col being called
    mock_db.list_collection_names.assert_called_once()
    mock_collection.insert_one.assert_called_once_with({"_id": 0, "placeholder": True})
    mock_collection.delete_one.assert_called_once_with({"_id": 0})
    assert mongo_vector.index_name == "test_collection_vector_index"
    mock_collection.list_search_indexes.assert_any_call(name="test_collection_vector_index")
    mock_collection.list_search_indexes.assert_any_call(name="test_collection_text_search_index")
    assert mock_collection.list_search_indexes.call_count == 2
    # Two indexes created: vector search + text search
    assert mock_collection.create_search_index.call_count == 2
    args, _ = mock_collection.create_search_index.call_args_list[0]
    search_index_model = args[0].document
    assert search_index_model == {
        "name": "test_collection_vector_index",
        "type": "vectorSearch",
        "definition": {
            "fields": [
                {
                    "type": "vector",
                    "path": "embedding",
                    "numDimensions": 1536,
                    "similarity": "cosine",
                }
            ]
        },
    }
    assert mongo_vector.collection == mock_collection


def test_insert(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    vectors = [[0.1] * 1536, [0.2] * 1536]
    payloads = [{"name": "vector1"}, {"name": "vector2"}]
    ids = ["id1", "id2"]

    mongo_vector.insert(vectors, payloads, ids)
    expected_records = [
        ({"_id": ids[0], "embedding": vectors[0], "payload": payloads[0]}),
        ({"_id": ids[1], "embedding": vectors[1], "payload": payloads[1]}),
    ]
    mock_collection.insert_many.assert_called_once_with(expected_records)


def test_search(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    query_vector = [0.1] * 1536
    mock_collection.aggregate.return_value = [
        {"_id": "id1", "score": 0.9, "payload": {"key": "value1"}},
        {"_id": "id2", "score": 0.8, "payload": {"key": "value2"}},
    ]
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    results = mongo_vector.search("query_str", query_vector, top_k=2)
    mock_collection.list_search_indexes.assert_called_with(name="test_collection_vector_index")
    mock_collection.aggregate.assert_called_once_with(
        [
            {
                "$vectorSearch": {
                    "index": "test_collection_vector_index",
                    "limit": 2,
                    "numCandidates": 40,
                    "queryVector": query_vector,
                    "path": "embedding",
                },
            },
            {"$set": {"score": {"$meta": "vectorSearchScore"}}},
            {"$project": {"embedding": 0}},
        ]
    )
    assert len(results) == 2
    assert results[0].id == "id1"
    assert results[0].score == 0.9
    assert results[0].payload == {"key": "value1"}


def test_search_with_filters(mongo_vector_fixture):
    """Test search with agent_id and run_id filters."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    query_vector = [0.1] * 1536
    mock_collection.aggregate.return_value = [
        {"_id": "id1", "score": 0.9, "payload": {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}},
    ]
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    filters = {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}
    results = mongo_vector.search("query_str", query_vector, top_k=2, filters=filters)
    
    # Verify that the aggregation pipeline includes the filter stage
    mock_collection.aggregate.assert_called_once()
    pipeline = mock_collection.aggregate.call_args[0][0]
    
    # Check that the pipeline has the expected stages
    assert len(pipeline) == 4  # vectorSearch, match, set, project
    
    # Check that the match stage is present with the correct filters
    match_stage = pipeline[1]
    assert "$match" in match_stage
    assert match_stage["$match"]["$and"] == [
        {"payload.user_id": "alice"},
        {"payload.agent_id": "agent1"},
        {"payload.run_id": "run1"}
    ]
    
    assert len(results) == 1
    assert results[0].payload["user_id"] == "alice"
    assert results[0].payload["agent_id"] == "agent1"
    assert results[0].payload["run_id"] == "run1"


def test_search_with_single_filter(mongo_vector_fixture):
    """Test search with single filter."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    query_vector = [0.1] * 1536
    mock_collection.aggregate.return_value = [
        {"_id": "id1", "score": 0.9, "payload": {"user_id": "alice"}},
    ]
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    filters = {"user_id": "alice"}
    results = mongo_vector.search("query_str", query_vector, top_k=2, filters=filters)
    
    # Verify that the aggregation pipeline includes the filter stage
    mock_collection.aggregate.assert_called_once()
    pipeline = mock_collection.aggregate.call_args[0][0]
    
    # Check that the match stage is present with the correct filter
    match_stage = pipeline[1]
    assert "$match" in match_stage
    assert match_stage["$match"]["$and"] == [{"payload.user_id": "alice"}]
    
    assert len(results) == 1
    assert results[0].payload["user_id"] == "alice"


def test_search_with_no_filters(mongo_vector_fixture):
    """Test search with no filters."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    query_vector = [0.1] * 1536
    mock_collection.aggregate.return_value = [
        {"_id": "id1", "score": 0.9, "payload": {"key": "value1"}},
    ]
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    results = mongo_vector.search("query_str", query_vector, top_k=2, filters=None)
    
    # Verify that the aggregation pipeline does not include the filter stage
    mock_collection.aggregate.assert_called_once()
    pipeline = mock_collection.aggregate.call_args[0][0]
    
    # Check that the pipeline has only the expected stages (no match stage)
    assert len(pipeline) == 3  # vectorSearch, set, project
    
    assert len(results) == 1


def test_delete(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    vector_id = "id1"
    mock_collection.delete_one.return_value = MagicMock(deleted_count=1)
    
    # Reset the mock to clear calls from fixture setup
    mock_collection.delete_one.reset_mock()

    mongo_vector.delete(vector_id=vector_id)

    mock_collection.delete_one.assert_called_once_with({"_id": vector_id})


def test_update(mongo_vector_fixture):
    """
    Test that update() uses dot notation for payload fields instead of replacing
    the entire payload document.
    """
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    vector_id = "id1"
    updated_vector = [0.3] * 1536
    updated_payload = {"name": "updated_vector"}

    mock_collection.update_one.return_value = MagicMock(matched_count=1)

    assert mongo_vector.update(vector_id=vector_id, vector=updated_vector, payload=updated_payload) is True

    # Should use dot notation (payload.name) instead of full replacement (payload)
    mock_collection.update_one.assert_called_once_with(
        {"_id": vector_id}, {"$set": {"embedding": updated_vector, "payload.name": "updated_vector"}}
    )


def test_update_payload_only_uses_dot_notation(mongo_vector_fixture):
    """
    Test that updating only the payload uses dot notation for each field,
    preserving existing metadata fields not included in the update.
    """
    mongo_vector, mock_collection, _ = mongo_vector_fixture

    mock_collection.update_one.return_value = MagicMock(matched_count=1)

    result = mongo_vector.update(
        vector_id="id1",
        payload={"data": "updated text", "hash": "def456", "updated_at": "2025-06-01"},
    )

    set_arg = mock_collection.update_one.call_args[0][1]["$set"]

    # Only the specified fields should be in $set, using dot notation
    assert set_arg == {
        "payload.data": "updated text",
        "payload.hash": "def456",
        "payload.updated_at": "2025-06-01",
    }
    # "payload" key itself should NOT appear (that would replace the whole document)
    assert "payload" not in set_arg
    assert result is True


def test_update_vector_only_does_not_touch_payload(mongo_vector_fixture):
    """Test that updating only the vector does not touch any payload fields."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture

    mock_collection.update_one.return_value = MagicMock(matched_count=1)

    mongo_vector.update(vector_id="id1", vector=[0.7, 0.8, 0.9])

    set_arg = mock_collection.update_one.call_args[0][1]["$set"]
    assert set_arg == {"embedding": [0.7, 0.8, 0.9]}
    assert not any(k.startswith("payload.") for k in set_arg)


def test_update_missing_id_returns_false_without_upsert(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.update_one.return_value = MagicMock(matched_count=0, modified_count=0)
    mock_collection.insert_one.reset_mock()  # create_col inserts a placeholder during setup

    assert mongo_vector.update(vector_id="gone", vector=[0.1], payload={"data": "x"}) is False

    mock_collection.update_one.assert_called_once_with(
        {"_id": "gone"}, {"$set": {"embedding": [0.1], "payload.data": "x"}}
    )
    mock_collection.insert_one.assert_not_called()
    mock_collection.replace_one.assert_not_called()


def test_update_with_unchanged_values_returns_true(mongo_vector_fixture):
    # An identical write matches the document but modifies nothing; the document still exists.
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.update_one.return_value = MagicMock(matched_count=1, modified_count=0)

    assert mongo_vector.update(vector_id="id1", payload={"data": "same"}) is True


def test_get(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    vector_id = "id1"
    mock_collection.find_one.return_value = {"_id": vector_id, "payload": {"key": "value"}}

    result = mongo_vector.get(vector_id=vector_id)

    mock_collection.find_one.assert_called_once_with({"_id": vector_id})
    assert result.id == vector_id
    assert result.payload == {"key": "value"}


def test_list_cols(mongo_vector_fixture):
    mongo_vector, _, mock_db = mongo_vector_fixture
    mock_db.list_collection_names.return_value = ["collection1", "collection2"]
    
    # Reset the mock to clear calls from fixture setup
    mock_db.list_collection_names.reset_mock()

    result = mongo_vector.list_cols()

    mock_db.list_collection_names.assert_called_once()
    assert result == ["collection1", "collection2"]


def test_delete_col(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture

    mongo_vector.delete_col()

    mock_collection.drop.assert_called_once()


def test_col_info(mongo_vector_fixture):
    mongo_vector, mock_collection, mock_db = mongo_vector_fixture
    mock_db.command.return_value = {"count": 10, "size": 1024}

    result = mongo_vector.col_info()

    mock_db.command.assert_called_once_with("collstats", "test_collection")
    assert result["name"] == "test_collection"
    assert result["count"] == 10
    assert result["size"] == 1024


def test_list(mongo_vector_fixture):
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    # Mock the cursor to return the expected data
    mock_cursor = mock_collection.find.return_value
    mock_cursor.__iter__.return_value = [
        {"_id": "id1", "payload": {"key": "value1"}},
        {"_id": "id2", "payload": {"key": "value2"}},
    ]

    results = mongo_vector.list(top_k=2)

    mock_collection.find.assert_called_once_with({})
    mock_cursor.limit.assert_called_once_with(2)
    assert len(results) == 1
    assert len(results[0]) == 2
    assert results[0][0].id == "id1"
    assert results[0][0].payload == {"key": "value1"}


def test_list_with_filters(mongo_vector_fixture):
    """Test list with agent_id and run_id filters."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    # Mock the cursor to return the expected data
    mock_cursor = mock_collection.find.return_value
    mock_cursor.__iter__.return_value = [
        {"_id": "id1", "payload": {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}},
    ]

    filters = {"user_id": "alice", "agent_id": "agent1", "run_id": "run1"}
    results = mongo_vector.list(filters=filters, top_k=2)

    # Verify that the find method was called with the correct query
    expected_query = {
        "$and": [
            {"payload.user_id": "alice"},
            {"payload.agent_id": "agent1"},
            {"payload.run_id": "run1"}
        ]
    }
    mock_collection.find.assert_called_once_with(expected_query)
    mock_cursor.limit.assert_called_once_with(2)

    assert len(results) == 1
    assert len(results[0]) == 1
    assert results[0][0].payload["user_id"] == "alice"
    assert results[0][0].payload["agent_id"] == "agent1"
    assert results[0][0].payload["run_id"] == "run1"


def test_list_with_single_filter(mongo_vector_fixture):
    """Test list with single filter."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    # Mock the cursor to return the expected data
    mock_cursor = mock_collection.find.return_value
    mock_cursor.__iter__.return_value = [
        {"_id": "id1", "payload": {"user_id": "alice"}},
    ]

    filters = {"user_id": "alice"}
    results = mongo_vector.list(filters=filters, top_k=2)

    # Verify that the find method was called with the correct query
    expected_query = {
        "$and": [
            {"payload.user_id": "alice"}
        ]
    }
    mock_collection.find.assert_called_once_with(expected_query)
    mock_cursor.limit.assert_called_once_with(2)

    assert len(results) == 1
    assert len(results[0]) == 1
    assert results[0][0].payload["user_id"] == "alice"


def test_list_with_no_filters(mongo_vector_fixture):
    """Test list with no filters."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    # Mock the cursor to return the expected data
    mock_cursor = mock_collection.find.return_value
    mock_cursor.__iter__.return_value = [
        {"_id": "id1", "payload": {"key": "value1"}},
    ]

    results = mongo_vector.list(filters=None, top_k=2)

    # Verify that the find method was called with empty query
    mock_collection.find.assert_called_once_with({})
    mock_cursor.limit.assert_called_once_with(2)

    assert len(results) == 1
    assert len(results[0]) == 1


def test_search_rejects_operator_injection(mongo_vector_fixture):
    """Filter values containing MongoDB operators (dicts) must be rejected."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    with pytest.raises(ValueError, match="not a dict"):
        mongo_vector.search("q", [0.1] * 1536, top_k=2, filters={"user_id": {"$ne": ""}})


def test_list_rejects_operator_injection(mongo_vector_fixture):
    """list() must also reject MongoDB operator injection."""
    mongo_vector, _, _ = mongo_vector_fixture

    with pytest.raises(ValueError, match="not a dict"):
        mongo_vector.list(filters={"user_id": {"$regex": ".*"}})


def test_search_allows_scalar_filter_values(mongo_vector_fixture):
    """Normal scalar filter values (str, int, bool) must still work."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.aggregate.return_value = []
    mock_collection.list_search_indexes.return_value = ["test_collection_vector_index"]

    mongo_vector.search("q", [0.1] * 1536, top_k=2, filters={"user_id": "alice", "count": 5})


def test_insert_write_failure_raises(mongo_vector_fixture):
    """#7997: a rejected insert must not be logged and swallowed — Memory would
    report the memory as stored and lose the only chance to retry it."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.insert_many.side_effect = PyMongoError("write rejected")

    with pytest.raises(PyMongoError, match="write rejected"):
        mongo_vector.insert([[0.1] * 1536], [{"name": "vector1"}], ["id1"])


def test_update_write_failure_raises(mongo_vector_fixture):
    """#7997: a failed update used to fall through to a None return, which
    callers read as 'document not found' rather than a failed write."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.update_one.side_effect = PyMongoError("write rejected")

    with pytest.raises(PyMongoError, match="write rejected"):
        mongo_vector.update(vector_id="id1", payload={"data": "x"})


def test_delete_write_failure_raises(mongo_vector_fixture):
    """#7997: a failed delete must surface as an error, not as success."""
    mongo_vector, mock_collection, _ = mongo_vector_fixture
    mock_collection.delete_one.side_effect = PyMongoError("write rejected")

    with pytest.raises(PyMongoError, match="write rejected"):
        mongo_vector.delete(vector_id="id1")
