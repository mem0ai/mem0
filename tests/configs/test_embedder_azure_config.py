from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from mem0.configs.base import AzureConfig
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.utils.factory import EmbedderFactory


@pytest.mark.parametrize(
    "azure",
    [
        AzureConfig(),
        AzureConfig(
            api_key="test-key", azure_endpoint="https://example.openai.azure.com", default_headers={"X-Test": "v"}
        ),
    ],
)
def test_constructor_accepts_annotated_azure_config(azure):
    config = BaseEmbedderConfig(azure_kwargs=azure)

    assert isinstance(config.azure_kwargs, AzureConfig)
    assert config.azure_kwargs.model_dump() == azure.model_dump()


def test_normalized_azure_settings_can_be_reused():
    first = BaseEmbedderConfig(azure_kwargs={"api_key": "test-key", "azure_deployment": "embedding"})

    second = BaseEmbedderConfig(azure_kwargs=first.azure_kwargs)

    assert second.azure_kwargs.api_key == "test-key"
    assert second.azure_kwargs.azure_deployment == "embedding"


def test_factory_passes_typed_azure_settings_to_provider():
    azure = AzureConfig(api_key="test-key", azure_deployment="embedding")
    supplied = {"model": "embedding-model", "azure_kwargs": azure}
    with patch("mem0.utils.factory.load_class", return_value=Mock()) as load:
        EmbedderFactory.create("azure_openai", supplied, None)

    built = load.return_value.call_args.args[0]
    assert built.model == "embedding-model"
    assert built.azure_kwargs.model_dump() == azure.model_dump()
    assert supplied["azure_kwargs"] is azure


@pytest.mark.parametrize("azure", [None, {"api_key": "test-key", "default_headers": {"X-Test": "v"}}])
def test_existing_default_and_dictionary_inputs_still_work(azure):
    config = BaseEmbedderConfig(azure_kwargs=azure)

    assert isinstance(config.azure_kwargs, AzureConfig)
    assert config.azure_kwargs.api_key == (azure["api_key"] if azure else None)


def test_invalid_dictionary_keeps_azure_validation():
    with pytest.raises(ValidationError, match="api_key"):
        BaseEmbedderConfig(azure_kwargs={"api_key": 123})
