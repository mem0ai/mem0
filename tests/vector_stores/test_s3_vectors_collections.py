from datetime import datetime, timezone

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from mem0.vector_stores.s3_vectors import S3Vectors


@pytest.fixture
def store_and_stubber():
    client = boto3.client(
        "s3vectors", region_name="us-east-1", aws_access_key_id="testing", aws_secret_access_key="testing"
    )
    try:
        store = S3Vectors.__new__(S3Vectors)
        store.client = client
        store.vector_bucket_name = "test-bucket"
        with Stubber(client) as stubber:
            yield store, stubber
    finally:
        client.close()


def index_summary(name):
    return {
        "indexName": name,
        "vectorBucketName": "test-bucket",
        "indexArn": f"arn:aws:s3vectors:us-east-1:123456789012:bucket/test-bucket/index/{name}",
        "creationTime": datetime(2026, 1, 1, tzinfo=timezone.utc),
    }


def test_list_cols_follows_all_page_tokens(store_and_stubber):
    store, stubber = store_and_stubber
    stubber.add_response(
        "list_indexes",
        {"indexes": [index_summary("alpha")], "nextToken": "page-2"},
        {"vectorBucketName": "test-bucket"},
    )
    stubber.add_response(
        "list_indexes",
        {"indexes": [index_summary("beta")], "nextToken": "page-3"},
        {"vectorBucketName": "test-bucket", "nextToken": "page-2"},
    )
    stubber.add_response(
        "list_indexes",
        {"indexes": [index_summary("gamma")]},
        {"vectorBucketName": "test-bucket", "nextToken": "page-3"},
    )

    assert store.list_cols() == ["alpha", "beta", "gamma"]
    stubber.assert_no_pending_responses()


def test_list_cols_continues_after_empty_page(store_and_stubber):
    store, stubber = store_and_stubber
    stubber.add_response("list_indexes", {"indexes": [], "nextToken": "page-2"}, {"vectorBucketName": "test-bucket"})
    stubber.add_response(
        "list_indexes", {"indexes": [index_summary("beta")]}, {"vectorBucketName": "test-bucket", "nextToken": "page-2"}
    )

    assert store.list_cols() == ["beta"]
    stubber.assert_no_pending_responses()


@pytest.mark.parametrize("names", [[], ["alpha", "beta"]])
def test_list_cols_preserves_single_page_results(store_and_stubber, names):
    store, stubber = store_and_stubber
    stubber.add_response(
        "list_indexes", {"indexes": [index_summary(name) for name in names]}, {"vectorBucketName": "test-bucket"}
    )

    assert store.list_cols() == names
    stubber.assert_no_pending_responses()


def test_list_cols_propagates_later_page_error(store_and_stubber):
    store, stubber = store_and_stubber
    stubber.add_response(
        "list_indexes",
        {"indexes": [index_summary("alpha")], "nextToken": "page-2"},
        {"vectorBucketName": "test-bucket"},
    )
    stubber.add_client_error(
        "list_indexes",
        service_error_code="InternalServerException",
        service_message="temporary failure",
        expected_params={"vectorBucketName": "test-bucket", "nextToken": "page-2"},
    )

    with pytest.raises(ClientError, match="temporary failure"):
        store.list_cols()
    stubber.assert_no_pending_responses()
