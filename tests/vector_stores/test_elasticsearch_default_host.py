import pytest
from pydantic import ValidationError

pytest.importorskip("elasticsearch", reason="elasticsearch-py not installed")

from mem0.configs.vector_stores.elasticsearch import ElasticsearchConfig
from mem0.configs.vector_stores.vector_store import VectorStoreConfig


def test_config_uses_localhost_when_host_is_omitted():
    config = ElasticsearchConfig()

    assert config.host == "localhost"
    assert config.port == 9200


def test_config_uses_default_host_when_only_port_is_provided():
    config = ElasticsearchConfig(port=9300)

    assert config.host == "localhost"
    assert config.port == 9300


@pytest.mark.parametrize("host", [None, ""])
def test_config_rejects_explicit_empty_host_without_cloud_id(host):
    with pytest.raises(ValidationError, match="Either cloud_id or host must be provided"):
        ElasticsearchConfig(host=host)


def test_vector_store_config_preserves_elasticsearch_default_host():
    config = VectorStoreConfig(provider="elasticsearch", config={})

    assert config.config.host == "localhost"
    assert config.config.port == 9200
