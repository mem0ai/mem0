from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from mem0.configs.rerankers.base import BaseRerankerConfig
from mem0.configs.rerankers.cohere import CohereRerankerConfig
from mem0.configs.rerankers.llm import LLMRerankerConfig
from mem0.utils.factory import RerankerFactory


def test_base_config_uses_cohere_defaults_and_reranks(mock_cohere):
    _, client = mock_cohere
    client.rerank.return_value = SimpleNamespace(results=[SimpleNamespace(index=1, relevance_score=0.9)])
    config = BaseRerankerConfig(api_key="test-key", top_k=1)

    reranker = RerankerFactory.create("cohere", config)
    results = reranker.rerank("pets", [{"id": "other", "memory": "taxes"}, {"id": "pet", "memory": "dog"}])

    assert results == [{"id": "pet", "memory": "dog", "rerank_score": 0.9}]
    assert client.rerank.call_args.kwargs["model"] == CohereRerankerConfig().model
    assert client.rerank.call_args.kwargs["top_n"] == 1
    assert config.model is None


def test_base_config_uses_llm_defaults():
    config = BaseRerankerConfig(top_k=1)
    with patch("mem0.reranker.llm_reranker.LlmFactory.create", return_value=Mock()) as create:
        reranker = RerankerFactory.create("llm_reranker", config)

    defaults = LLMRerankerConfig()
    assert reranker.config.model == defaults.model
    assert create.call_args.args[0] == defaults.provider


def test_provider_config_keeps_custom_settings():
    config = CohereRerankerConfig(model="custom-reranker", return_documents=True, top_k=2)
    with patch("mem0.utils.factory.load_class", return_value=Mock()) as load:
        RerankerFactory.create("cohere", config)

    built = load.return_value.call_args.args[0]
    assert built.model == "custom-reranker"
    assert built.return_documents is True
    assert built.top_k == 2


def test_base_config_kwargs_override_without_mutating_input():
    config = BaseRerankerConfig(top_k=3)
    with patch("mem0.utils.factory.load_class", return_value=Mock()) as load:
        RerankerFactory.create("cohere", config, top_k=1)

    assert load.return_value.call_args.args[0].top_k == 1
    assert config.top_k == 3


def test_explicit_none_still_uses_provider_validation():
    with pytest.raises(ValidationError, match="model"):
        RerankerFactory.create("llm_reranker", BaseRerankerConfig(model=None))
