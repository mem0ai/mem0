from unittest.mock import Mock, patch

import pytest

from mem0.configs.llms.anthropic import AnthropicConfig
from mem0.configs.llms.aws_bedrock import AWSBedrockConfig
from mem0.configs.llms.azure import AzureOpenAIConfig
from mem0.configs.llms.base import BaseLlmConfig
from mem0.configs.llms.ollama import OllamaConfig
from mem0.configs.llms.openai import OpenAIConfig
from mem0.utils.factory import LlmFactory


def _capture_config(provider_name, config):
    """Build an LLM via the factory and return the config it was constructed with."""
    captured = {}

    def fake_llm_class(built_config):
        captured["config"] = built_config
        return Mock()

    with patch("mem0.utils.factory.load_class", return_value=fake_llm_class):
        LlmFactory.create(provider_name, config)

    return captured["config"]


def test_base_to_openai_preserves_reasoning_fields():
    base_config = BaseLlmConfig(model="o3", reasoning_effort="high", is_reasoning_model=True)

    built = _capture_config("openai", base_config)

    assert isinstance(built, OpenAIConfig)
    assert built.reasoning_effort == "high"
    assert built.is_reasoning_model is True


def test_base_to_kwargs_provider_preserves_reasoning_fields():
    # AWSBedrockConfig accepts the reasoning fields via **kwargs, so they must survive.
    base_config = BaseLlmConfig(model="amazon.nova", reasoning_effort="medium", is_reasoning_model=True)

    built = _capture_config("aws_bedrock", base_config)

    assert isinstance(built, AWSBedrockConfig)
    assert built.reasoning_effort == "medium"
    assert built.is_reasoning_model is True


def test_base_to_provider_without_reasoning_fields_still_builds():
    # Anthropic config does not accept reasoning_effort/is_reasoning_model;
    # the conversion must not forward unsupported kwargs to it.
    base_config = BaseLlmConfig(model="claude-3-5-sonnet-20240620")

    built = _capture_config("anthropic", base_config)

    assert isinstance(built, AnthropicConfig)
    assert built.model == "claude-3-5-sonnet-20240620"


def test_dict_config_not_mutated_by_kwargs():
    config = {"model": "gpt-4o-mini"}

    with patch("mem0.utils.factory.load_class", return_value=Mock(return_value=Mock())):
        LlmFactory.create("openai", config, api_key="secret")

    assert config == {"model": "gpt-4o-mini"}


@pytest.mark.parametrize(
    "provider,config,field,expected",
    [
        (
            "openai",
            OpenAIConfig(openai_base_url="http://localhost:8000/v1", store=False),
            "openai_base_url",
            "http://localhost:8000/v1",
        ),
        ("ollama", OllamaConfig(ollama_base_url="http://localhost:11435"), "ollama_base_url", "http://localhost:11435"),
        (
            "aws_bedrock",
            AWSBedrockConfig(aws_region="eu-west-1", model_kwargs={"stop_sequences": ["END"]}),
            "model_kwargs",
            {"stop_sequences": ["END"]},
        ),
    ],
)
def test_provider_config_preserves_provider_settings(provider, config, field, expected):
    built = _capture_config(provider, config)

    assert getattr(built, field) == expected
    if provider == "openai":
        assert built.store is False


def test_provider_config_override_preserves_callback_and_does_not_mutate_input():
    callback = Mock()
    config = OpenAIConfig(model="original", openai_base_url="http://localhost:8000/v1", response_callback=callback)
    with patch("mem0.utils.factory.load_class", return_value=Mock()) as load:
        LlmFactory.create("openai", config, model="override")

    built = load.return_value.call_args.args[0]
    assert built.model == "override"
    assert built.openai_base_url == "http://localhost:8000/v1"
    assert built.response_callback is callback
    assert config.model == "original"


def test_provider_config_preserves_azure_deployment():
    config = AzureOpenAIConfig(
        azure_kwargs={
            "azure_endpoint": "https://example.openai.azure.com",
            "azure_deployment": "deployment",
            "api_version": "2024-02-01",
        }
    )

    built = _capture_config("azure_openai", config)

    assert built.azure_kwargs == config.azure_kwargs
