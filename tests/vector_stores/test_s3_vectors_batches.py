import pytest
from botocore.exceptions import ClientError

from mem0.vector_stores.s3_vectors import S3Vectors


@pytest.fixture
def store_and_client(mocker):
    client = mocker.Mock()
    mocker.patch("mem0.vector_stores.s3_vectors.boto3.client", return_value=client)
    store = S3Vectors("test-bucket", "test-index", 2)
    return store, client


@pytest.mark.parametrize("count", [0, 1, 499, 500, 501, 1001])
def test_insert_respects_service_batches_without_losing_records(store_and_client, count):
    store, client = store_and_client
    persisted = []

    def put_vectors(**params):
        batch = params["vectors"]
        if not 1 <= len(batch) <= 500:
            raise ClientError(
                {"Error": {"Code": "ValidationException", "Message": "Invalid vector count"}}, "PutVectors"
            )
        persisted.extend(batch)

    client.put_vectors.side_effect = put_vectors
    vectors = [[float(i), 1.0] for i in range(count)]
    payloads = [{"data": f"memory {i}"} for i in range(count)]
    ids = [f"id-{i}" for i in range(count)]

    store.insert(vectors=vectors, payloads=payloads, ids=ids)

    assert persisted == [
        {"key": ids[i], "data": {"float32": vectors[i]}, "metadata": payloads[i]} for i in range(count)
    ]
    assert client.put_vectors.call_count == (count + 499) // 500


def test_insert_preserves_default_metadata_across_batches(store_and_client):
    store, client = store_and_client

    store.insert(vectors=[[1.0, 0.0]] * 501, ids=[str(i) for i in range(501)])

    assert all(
        row["metadata"] == {} for request in client.put_vectors.call_args_list for row in request.kwargs["vectors"]
    )
    assert [len(request.kwargs["vectors"]) for request in client.put_vectors.call_args_list] == [500, 1]


def test_insert_propagates_later_batch_failure(store_and_client):
    store, client = store_and_client
    error = ClientError({"Error": {"Code": "InternalServerException", "Message": "temporary failure"}}, "PutVectors")
    client.put_vectors.side_effect = [{}, error]

    with pytest.raises(ClientError, match="temporary failure"):
        store.insert(vectors=[[1.0, 0.0]] * 501, ids=[str(i) for i in range(501)])

    assert client.put_vectors.call_count == 2
