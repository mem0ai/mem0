import pytest
from pydantic import ValidationError

from mem0.configs.base import AzureConfig
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.utils.factory import EmbedderFactory


def test_azure_kwargs_accepts_azure_config_instance():
    azure = AzureConfig(api_key="test-key", azure_deployment="embedding")

    config = BaseEmbedderConfig(azure_kwargs=azure)

    assert isinstance(config.azure_kwargs, AzureConfig)
    assert config.azure_kwargs.api_key == "test-key"
    assert config.azure_kwargs.azure_deployment == "embedding"


def test_azure_kwargs_normalizes_dict():
    config = BaseEmbedderConfig(azure_kwargs={"api_key": "test-key", "azure_deployment": "embedding"})

    assert isinstance(config.azure_kwargs, AzureConfig)
    assert config.azure_kwargs.azure_deployment == "embedding"


def test_azure_kwargs_defaults_to_empty_azure_config():
    config = BaseEmbedderConfig()

    assert isinstance(config.azure_kwargs, AzureConfig)
    assert config.azure_kwargs.api_key is None


def test_azure_kwargs_rejects_non_mapping():
    with pytest.raises(ValidationError):
        BaseEmbedderConfig(azure_kwargs="not-a-mapping")


def test_normalized_azure_kwargs_can_be_reused():
    first = BaseEmbedderConfig(azure_kwargs={"azure_deployment": "embedding"})
    second = BaseEmbedderConfig(azure_kwargs=first.azure_kwargs)

    assert second.azure_kwargs.azure_deployment == "embedding"


def test_factory_preserves_typed_azure_kwargs(mocker):
    azure = AzureConfig(azure_deployment="embedding")
    supplied = {"model": "embedding-model", "azure_kwargs": azure}
    provider = mocker.patch("mem0.utils.factory.load_class").return_value

    EmbedderFactory.create("azure_openai", supplied, None)

    config = provider.call_args.args[0]
    assert config.model == "embedding-model"
    assert config.azure_kwargs.azure_deployment == "embedding"
    assert supplied["azure_kwargs"] is azure
