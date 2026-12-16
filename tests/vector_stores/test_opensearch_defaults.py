from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

pytest.importorskip("opensearchpy", reason="opensearch-py not installed")

from mem0.configs.vector_stores.opensearch import OpenSearchConfig
from mem0.vector_stores.opensearch import OpenSearchDB


def test_config_uses_localhost_when_host_is_omitted():
    config = OpenSearchConfig(collection_name="memories", embedding_model_dims=2)

    assert config.host == "localhost"
    assert config.port == 9200


@pytest.mark.parametrize("host", [None, ""])
def test_config_rejects_explicit_empty_host(host):
    with pytest.raises(ValidationError):
        OpenSearchConfig(collection_name="memories", embedding_model_dims=2, host=host)


def test_config_preserves_explicit_host_and_port():
    config = OpenSearchConfig(host="example.test", port=9201)

    assert config.host == "example.test"
    assert config.port == 9201


def test_db_uses_default_hosts_when_host_is_omitted():
    client = MagicMock()
    client.indices.exists.return_value = True

    with patch("mem0.vector_stores.opensearch.OpenSearch", return_value=client) as create_client:
        OpenSearchDB(collection_name="memories", embedding_model_dims=2)

    assert create_client.call_args.kwargs["hosts"] == [{"host": "localhost", "port": 9200}]
