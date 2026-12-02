import pytest
from botocore.exceptions import ClientError

from mem0.memory.main import Memory
from mem0.vector_stores.s3_vectors import S3Vectors


@pytest.fixture
def store_and_client(mocker):
    client = mocker.Mock()
    mocker.patch("mem0.vector_stores.s3_vectors.boto3.client", return_value=client)
    store = S3Vectors(vector_bucket_name="test-bucket", collection_name="test-index", embedding_model_dims=2)
    return store, client


def set_pages(client, pages):
    def paginate(**params):
        if not 1 <= params.get("maxResults", 500) <= 1000:
            raise ClientError(
                {"Error": {"Code": "ValidationException", "Message": "Invalid maxResults"}}, "ListVectors"
            )
        return iter(pages)

    client.get_paginator.return_value.paginate.side_effect = paginate


@pytest.mark.parametrize("top_k", [None, 20, 1000, 1001, 1500, 10000])
def test_list_total_limit_can_span_service_pages(store_and_client, top_k):
    store, client = store_and_client
    vectors = [{"key": f"id-{i}", "metadata": {"data": f"memory {i}"}} for i in range(1505)]
    set_pages(client, [{"vectors": vectors[:1000]}, {"vectors": vectors[1000:]}])

    [results] = store.list(top_k=top_k)

    expected = vectors if top_k is None else vectors[:top_k]
    assert [result.id for result in results] == [vector["key"] for vector in expected]


def test_exact_entity_lookup_reads_scoped_rows_from_later_pages(store_and_client):
    store, client = store_and_client
    set_pages(
        client,
        [
            {"vectors": [{"key": "other", "metadata": {"data": "Bob", "user_id": "other-user"}}]},
            {"vectors": [{"key": "entity", "metadata": {"data": " Alice ", "user_id": "user-1"}}]},
        ],
    )
    memory = Memory.__new__(Memory)
    memory._entity_store = store

    entities = memory._existing_entities_by_text({"user_id": "user-1"})

    assert list(entities) == ["alice"]
    assert entities["alice"].id == "entity"
