from unittest.mock import Mock, patch

import pytest

from mem0.vector_stores.weaviate import Weaviate


@pytest.mark.parametrize(
    ("cluster_url", "expected_port"),
    [
        ("http://localhost", 8080),
        ("http://localhost:8080", 8080),
        ("http://localhost:8090", 8090),
        ("http://localhost:8888", 8888),
    ],
)
def test_local_url_port_reaches_sdk_connection(cluster_url, expected_port):
    client = Mock()
    client.collections.exists.return_value = True
    headers = {"X-OpenAI-Api-Key": "test-key"}

    with patch("weaviate.connect.helpers.WeaviateClient", return_value=client) as create_client:
        store = Weaviate("memories", 2, cluster_url=cluster_url, additional_headers=headers)

    connection = create_client.call_args.kwargs["connection_params"]
    assert connection.http.host == "localhost"
    assert connection.http.port == expected_port
    assert connection.http.secure is False
    assert connection.grpc.port == 50051
    assert create_client.call_args.kwargs["additional_headers"] == headers
    assert store.client is client
