from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from mem0.configs.vector_stores.opensearch import OpenSearchConfig
from mem0.vector_stores.configs import VectorStoreConfig
from mem0.vector_stores.opensearch import OpenSearchDB


@pytest.mark.parametrize("options", [{}, {"collection_name": "memories"}])
def test_omitted_host_uses_configured_default(options):
    config = OpenSearchConfig(**options)

    assert config.host == "localhost"
    assert config.port == 9200


def test_provider_config_can_use_default_host():
    config = VectorStoreConfig(provider="opensearch", config={"collection_name": "memories"})

    assert config.config.host == "localhost"


def test_default_host_reaches_sdk_constructor():
    client = Mock()
    client.indices.exists.return_value = True
    with patch("mem0.vector_stores.opensearch.OpenSearch", return_value=client) as create_client:
        store = OpenSearchDB(collection_name="memories", embedding_model_dims=2)

    assert create_client.call_args.kwargs["hosts"] == [{"host": "localhost", "port": 9200}]
    assert store.client is client


@pytest.mark.parametrize("host", [None, ""])
def test_explicit_empty_host_remains_invalid(host):
    with pytest.raises(ValidationError, match="Host must be provided"):
        OpenSearchConfig(host=host)


def test_explicit_host_remains_unchanged():
    assert OpenSearchConfig(host="search.example").host == "search.example"
