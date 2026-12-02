from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from mem0.configs.rerankers.base import BaseRerankerConfig
from mem0.configs.rerankers.cohere import CohereRerankerConfig
from mem0.configs.rerankers.huggingface import HuggingFaceRerankerConfig
from mem0.configs.rerankers.llm import LLMRerankerConfig
from mem0.configs.rerankers.sentence_transformer import (
    SentenceTransformerRerankerConfig,
)
from mem0.configs.rerankers.zero_entropy import ZeroEntropyRerankerConfig
from mem0.reranker.llm_reranker import LLMReranker

CONFIG_CLASSES = [
    BaseRerankerConfig,
    CohereRerankerConfig,
    HuggingFaceRerankerConfig,
    LLMRerankerConfig,
    SentenceTransformerRerankerConfig,
    ZeroEntropyRerankerConfig,
]


@pytest.mark.parametrize("config_class", CONFIG_CLASSES, ids=lambda config_class: config_class.__name__)
@pytest.mark.parametrize("top_k", [0, -1, -10])
def test_config_rejects_nonpositive_result_limits(config_class, top_k):
    with pytest.raises(ValidationError, match="top_k"):
        config_class(top_k=top_k)


@pytest.mark.parametrize("config_class", CONFIG_CLASSES, ids=lambda config_class: config_class.__name__)
@pytest.mark.parametrize("top_k", [None, 1, 2])
def test_optional_and_positive_config_limits_remain_valid(config_class, top_k):
    assert config_class(top_k=top_k).top_k == top_k
    if top_k is None:
        assert config_class().top_k is None


@pytest.mark.parametrize("top_k", [0, -1, -10])
def test_bad_config_fails_before_llm_creation(top_k):
    with patch("mem0.reranker.llm_reranker.LlmFactory.create") as create:
        with pytest.raises(ValidationError, match="top_k"):
            LLMReranker({"top_k": top_k})

    create.assert_not_called()


@pytest.mark.parametrize(("top_k", "expected_ids"), [(None, [1, 2, 0]), (1, [1]), (2, [1, 2])])
def test_optional_and_positive_limits_keep_ranked_results(top_k, expected_ids):
    llm = Mock()
    llm.generate_response.side_effect = ["0.1", "0.9", "0.5"]
    with patch("mem0.reranker.llm_reranker.LlmFactory.create", return_value=llm):
        reranker = LLMReranker({"top_k": top_k})
        result = reranker.rerank("query", [{"id": i, "memory": f"doc-{i}"} for i in range(3)])

    assert [document["id"] for document in result] == expected_ids
