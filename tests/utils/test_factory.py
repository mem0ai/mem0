from unittest.mock import Mock, patch

from mem0.configs.llms.anthropic import AnthropicConfig
from mem0.configs.llms.aws_bedrock import AWSBedrockConfig
from mem0.configs.llms.base import BaseLlmConfig
from mem0.configs.llms.openai import OpenAIConfig
from mem0.configs.rerankers.base import BaseRerankerConfig
from mem0.configs.rerankers.cohere import CohereRerankerConfig
from mem0.configs.rerankers.llm import LLMRerankerConfig
from mem0.utils.factory import LlmFactory, RerankerFactory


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


def _capture_reranker_config(provider_name, config):
    """Build a reranker via the factory and return the config it was constructed with."""
    captured = {}

    def fake_reranker_class(built_config):
        captured["config"] = built_config
        return Mock()

    with patch("mem0.utils.factory.load_class", return_value=fake_reranker_class):
        RerankerFactory.create(provider_name, config)

    return captured["config"]


def test_base_reranker_config_uses_llm_provider_defaults():
    # Only top_k is set; provider/model must fall back to the provider defaults
    # instead of being copied as None and failing validation.
    built = _capture_reranker_config("llm_reranker", BaseRerankerConfig(top_k=1))

    assert isinstance(built, LLMRerankerConfig)
    assert built.provider == "openai"
    assert built.model == "gpt-5-mini"
    assert built.top_k == 1


def test_base_reranker_config_uses_cohere_provider_defaults():
    built = _capture_reranker_config("cohere", BaseRerankerConfig(top_k=2))

    assert isinstance(built, CohereRerankerConfig)
    assert built.model == "rerank-v3.5"
    assert built.return_documents is False
    assert built.top_k == 2


def test_base_reranker_config_forwards_explicit_fields():
    built = _capture_reranker_config("llm_reranker", BaseRerankerConfig(model="gpt-4o-mini", top_k=3))

    assert built.model == "gpt-4o-mini"
    assert built.provider == "openai"
    assert built.top_k == 3
