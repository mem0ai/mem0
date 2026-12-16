import logging
from unittest.mock import MagicMock, Mock, patch

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Column, MetaData, String, Table, create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import sessionmaker

from mem0.configs.vector_stores.supabase import IndexMeasure, IndexMethod
from mem0.vector_stores.supabase import VECS_MAX_QUERY_LIMIT, Supabase


@pytest.fixture
def mock_vecs_client():
    with patch("vecs.create_client") as mock_client:
        yield mock_client


@pytest.fixture
def mock_collection():
    collection = MagicMock()
    collection.name = "test_collection"
    collection.dimension = 1536
    collection.index = "ix_vector_cosine_ops_hnsw_m16_efc64_abc1234"
    collection.is_indexed_for_measure.return_value = True
    collection.__len__.return_value = 100
    return collection


@pytest.fixture
def supabase_instance(mock_vecs_client, mock_collection):
    # Set up the mock client to return our mock collection
    mock_vecs_client.return_value.get_or_create_collection.return_value = mock_collection
    mock_vecs_client.return_value.list_collections.return_value = ["test_collection"]

    instance = Supabase(
        connection_string="postgresql://user:password@localhost:5432/test",
        collection_name="test_collection",
        embedding_model_dims=1536,
        index_method=IndexMethod.HNSW,
        index_measure=IndexMeasure.COSINE,
    )

    return instance


def test_create_col(supabase_instance, mock_vecs_client, mock_collection):
    supabase_instance.create_col(1536)

    mock_vecs_client.return_value.get_or_create_collection.assert_called_with(name="test_collection", dimension=1536)
    mock_collection.create_index.assert_called_with(method="hnsw", measure="cosine_distance")


def test_insert_vectors(supabase_instance, mock_collection):
    vectors = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    payloads = [{"name": "vector1"}, {"name": "vector2"}]
    ids = ["id1", "id2"]

    supabase_instance.insert(vectors=vectors, payloads=payloads, ids=ids)

    expected_records = [("id1", [0.1, 0.2, 0.3], {"name": "vector1"}), ("id2", [0.4, 0.5, 0.6], {"name": "vector2"})]
    mock_collection.upsert.assert_called_once_with(expected_records)


def test_search_vectors(supabase_instance, mock_collection):
    mock_results = [("id1", 0.9, {"name": "vector1"}), ("id2", 0.8, {"name": "vector2"})]
    mock_collection.query.return_value = mock_results

    vectors = [[0.1, 0.2, 0.3]]
    filters = {"category": "test"}
    results = supabase_instance.search(query="", vectors=vectors, top_k=2, filters=filters)

    mock_collection.query.assert_called_once_with(
        data=vectors, limit=2, filters={"category": {"$eq": "test"}}, include_metadata=True, include_value=True
    )

    assert len(results) == 2
    assert results[0].id == "id1"
    assert results[0].score == pytest.approx(0.1)
    assert results[0].payload == {"name": "vector1"}


def test_delete_vector(supabase_instance, mock_collection):
    vector_id = "id1"
    supabase_instance.delete(vector_id=vector_id)
    mock_collection.delete.assert_called_once_with(["id1"])


def _session_matching(mock_collection, rowcount):
    """Give the collection a real vecs-shaped table and a session whose UPDATE matches `rowcount` rows."""
    columns = [Column("id", String, primary_key=True), Column("vec", Vector(3)), Column("metadata", postgresql.JSONB)]
    mock_collection.table = Table("test_collection", MetaData(), *columns)
    sess = mock_collection.client.Session.return_value.__enter__.return_value
    sess.execute.return_value.rowcount = rowcount
    return sess


def _executed_sql(sess):
    compiled = sess.execute.call_args[0][0].compile()
    return str(compiled), compiled.params


def test_update_vector(supabase_instance, mock_collection):
    sess = _session_matching(mock_collection, rowcount=1)
    new_vector = [0.7, 0.8, 0.9]
    new_payload = {"name": "updated_vector"}

    assert supabase_instance.update(vector_id="id1", vector=new_vector, payload=new_payload) is True
    sql, params = _executed_sql(sess)
    assert sql == "UPDATE test_collection SET vec=:vec, metadata=:metadata WHERE test_collection.id = :id_1"
    assert params == {"vec": new_vector, "metadata": new_payload, "id_1": "id1"}
    mock_collection.upsert.assert_not_called()


def test_update_missing_id_returns_false_without_writing(supabase_instance, mock_collection):
    """A memory deleted after Memory read it must stay deleted: an UPDATE matching no row returns False."""
    sess = _session_matching(mock_collection, rowcount=0)

    assert supabase_instance.update(vector_id="gone", vector=[0.1, 0.2, 0.3], payload={"data": "d"}) is False
    assert _executed_sql(sess)[0].startswith("UPDATE test_collection SET")
    mock_collection.upsert.assert_not_called()


def test_update_payload_only_leaves_vector_alone(supabase_instance, mock_collection):
    sess = _session_matching(mock_collection, rowcount=1)

    assert supabase_instance.update(vector_id="id1", payload={"data": "d"}) is True
    assert _executed_sql(sess) == (
        "UPDATE test_collection SET metadata=:metadata WHERE test_collection.id = :id_1",
        {"metadata": {"data": "d"}, "id_1": "id1"},
    )


def test_get_vector(supabase_instance, mock_collection):
    # Create a Mock object to represent the record
    mock_record = Mock()
    mock_record.id = "id1"
    mock_record.metadata = {"name": "vector1"}
    mock_record.values = [0.1, 0.2, 0.3]

    # Set the fetch return value to a list containing our mock record
    mock_collection.fetch.return_value = [mock_record]

    result = supabase_instance.get(vector_id="id1")

    mock_collection.fetch.assert_called_once_with(["id1"])
    assert result.id == "id1"
    assert result.payload == {"name": "vector1"}


def test_get_missing_returns_none(supabase_instance, mock_collection):
    # An unknown id yields an empty fetch; get() must return None (not []).
    mock_collection.fetch.return_value = []

    assert supabase_instance.get(vector_id="missing") is None


def test_list_vectors(supabase_instance, mock_collection):
    mock_query_results = [("id1", 0.9, {}), ("id2", 0.8, {})]
    mock_fetch_results = [("id1", [0.1, 0.2, 0.3], {"name": "vector1"}), ("id2", [0.4, 0.5, 0.6], {"name": "vector2"})]

    mock_collection.query.return_value = mock_query_results
    mock_collection.fetch.return_value = mock_fetch_results

    results = supabase_instance.list(top_k=2, filters={"category": "test"})

    assert len(results[0]) == 2
    assert results[0][0].id == "id1"
    assert results[0][0].payload == {"name": "vector1"}
    assert results[0][1].id == "id2"
    assert results[0][1].payload == {"name": "vector2"}


def test_col_info(supabase_instance, mock_collection):
    info = supabase_instance.col_info()

    assert info == {
        "name": "test_collection",
        "count": 100,
        "dimension": 1536,
        "index": {
            "name": "ix_vector_cosine_ops_hnsw_m16_efc64_abc1234",
            "measure": "cosine_distance",
            "is_indexed": True,
        },
    }


def test_search_clamps_top_k_to_vecs_limit(supabase_instance, mock_collection, caplog):
    mock_collection.query.return_value = []

    with caplog.at_level(logging.WARNING, logger="mem0.vector_stores.supabase"):
        supabase_instance.search(query="", vectors=[[0.1, 0.2, 0.3]], top_k=5000)

    mock_collection.query.assert_called_once_with(
        data=[[0.1, 0.2, 0.3]], limit=VECS_MAX_QUERY_LIMIT, filters=None, include_metadata=True, include_value=True
    )
    assert "5000" in caplog.text
    assert str(VECS_MAX_QUERY_LIMIT) in caplog.text


def test_search_does_not_clamp_top_k_within_limit(supabase_instance, mock_collection):
    mock_collection.query.return_value = []

    supabase_instance.search(query="", vectors=[[0.1, 0.2, 0.3]], top_k=5)

    mock_collection.query.assert_called_once_with(
        data=[[0.1, 0.2, 0.3]], limit=5, filters=None, include_metadata=True, include_value=True
    )


def test_list_clamps_top_k_to_vecs_limit(supabase_instance, mock_collection, caplog):
    mock_collection.query.return_value = []
    mock_collection.fetch.return_value = []

    with caplog.at_level(logging.WARNING, logger="mem0.vector_stores.supabase"):
        supabase_instance.list(top_k=5000)

    _, kwargs = mock_collection.query.call_args
    assert kwargs["limit"] == VECS_MAX_QUERY_LIMIT
    assert "5000" in caplog.text
    assert str(VECS_MAX_QUERY_LIMIT) in caplog.text


def test_col_info_does_not_raise(supabase_instance):
    info = supabase_instance.col_info()

    assert isinstance(info, dict)
    assert info["name"] == "test_collection"


def test_preprocess_filters(supabase_instance):
    # Test single filter
    single_filter = {"category": "test"}
    assert supabase_instance._preprocess_filters(single_filter) == {"category": {"$eq": "test"}}

    # Test multiple filters
    multi_filter = {"category": "test", "type": "document"}
    assert supabase_instance._preprocess_filters(multi_filter) == {
        "$and": [{"category": {"$eq": "test"}}, {"type": {"$eq": "document"}}]
    }

    # Test None filters
    assert supabase_instance._preprocess_filters(None) is None


def test_init_existing_collection_object_does_not_rebuild_index(mock_vecs_client, mock_collection):
    mock_vecs_client.return_value.list_collections.return_value = [mock_collection]
    mock_vecs_client.return_value.get_or_create_collection.return_value = mock_collection

    instance = Supabase(
        connection_string="postgresql://user:password@localhost:5432/test",
        collection_name="test_collection",
        embedding_model_dims=1536,
        index_method=IndexMethod.HNSW,
        index_measure=IndexMeasure.COSINE,
    )

    assert instance.list_cols() == ["test_collection"]
    assert instance.collection is mock_collection
    mock_vecs_client.return_value.get_or_create_collection.assert_called_once_with(
        name="test_collection", dimension=1536
    )
    mock_collection.create_index.assert_not_called()


def test_init_existing_collection_name_binds_collection_without_rebuilding_index(mock_vecs_client, mock_collection):
    mock_vecs_client.return_value.list_collections.return_value = ["test_collection"]
    mock_vecs_client.return_value.get_or_create_collection.return_value = mock_collection

    instance = Supabase(
        connection_string="postgresql://user:password@localhost:5432/test",
        collection_name="test_collection",
        embedding_model_dims=1536,
    )

    assert instance.collection is mock_collection
    mock_collection.create_index.assert_not_called()


def test_init_missing_collection_creates_collection_and_index(mock_vecs_client, mock_collection):
    mock_vecs_client.return_value.list_collections.return_value = []
    mock_vecs_client.return_value.get_or_create_collection.return_value = mock_collection

    instance = Supabase(
        connection_string="postgresql://user:password@localhost:5432/test",
        collection_name="test_collection",
        embedding_model_dims=1536,
        index_method=IndexMethod.HNSW,
        index_measure=IndexMeasure.COSINE,
    )

    assert instance.collection is mock_collection
    mock_vecs_client.return_value.get_or_create_collection.assert_called_once_with(
        name="test_collection", dimension=1536
    )
    mock_collection.create_index.assert_called_once_with(method="hnsw", measure="cosine_distance")


def test_get_and_delete_work_with_real_vecs_collection_methods(mock_vecs_client):
    import vecs

    engine = create_engine("sqlite:///:memory:")
    meta = MetaData()
    table = Table(
        "test_collection",
        meta,
        Column("id", String, primary_key=True),
        Column("vec", String),
        Column("metadata", JSON),
    )
    meta.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as sess, sess.begin():
        sess.execute(table.insert().values(id="id1", vec="[0.1,0.2]", metadata={"name": "vector1"}))

    col = object.__new__(vecs.Collection)
    col.name = "test_collection"
    col.table = table
    col.client = Mock(Session=Session)

    mock_vecs_client.return_value.list_collections.return_value = [col]
    mock_vecs_client.return_value.get_or_create_collection.return_value = col

    instance = Supabase(
        connection_string="postgresql://user:password@localhost:5432/test",
        collection_name="test_collection",
        embedding_model_dims=2,
    )

    got = instance.get("id1")
    assert got is not None
    assert got.id == "id1"
    assert got.payload == {"name": "vector1"}

    instance.delete("id1")
    assert instance.get("id1") is None
