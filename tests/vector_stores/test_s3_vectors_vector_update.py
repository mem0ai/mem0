import pytest
from botocore.exceptions import ClientError

from mem0.vector_stores.s3_vectors import S3Vectors


@pytest.fixture
def store_and_client(mocker):
    client = mocker.Mock()
    mocker.patch("mem0.vector_stores.s3_vectors.boto3.client", return_value=client)
    store = S3Vectors("test-bucket", "test-index", 2)
    return store, client


@pytest.mark.parametrize("metadata", [{"data": "Remember this", "user_id": "alice", "custom": "keep"}, {}])
def test_vector_only_update_preserves_existing_metadata(store_and_client, metadata):
    store, client = store_and_client
    client.get_vectors.return_value = {"vectors": [{"key": "memory-1", "metadata": metadata}]}

    store.update("memory-1", vector=[0.8, 0.2])

    assert client.put_vectors.call_args.kwargs["vectors"] == [
        {"key": "memory-1", "data": {"float32": [0.8, 0.2]}, "metadata": metadata}
    ]
    client.get_vectors.assert_called_once_with(
        vectorBucketName="test-bucket", indexName="test-index", keys=["memory-1"], returnData=False, returnMetadata=True
    )


@pytest.mark.parametrize("payload", [{"data": "Replacement"}, {}])
def test_explicit_payload_is_used_without_metadata_lookup(store_and_client, payload):
    store, client = store_and_client

    store.update("memory-1", vector=[0.8, 0.2], payload=payload)

    assert client.put_vectors.call_args.kwargs["vectors"][0]["metadata"] == payload
    client.get_vectors.assert_not_called()


def test_vector_only_update_does_not_recreate_missing_record(store_and_client):
    store, client = store_and_client
    client.get_vectors.return_value = {"vectors": []}

    assert store.update("missing", vector=[0.8, 0.2]) is False
    client.put_vectors.assert_not_called()


def test_metadata_read_failure_does_not_write_an_incomplete_record(store_and_client):
    store, client = store_and_client
    client.get_vectors.side_effect = ClientError(
        {"Error": {"Code": "InternalServerException", "Message": "temporary failure"}}, "GetVectors"
    )

    with pytest.raises(ClientError, match="temporary failure"):
        store.update("memory-1", vector=[0.8, 0.2])
    client.put_vectors.assert_not_called()
