import pytest
from pydantic import ValidationError

from mem0.configs.rerankers.base import BaseRerankerConfig
from mem0.configs.rerankers.cohere import CohereRerankerConfig
from mem0.configs.rerankers.huggingface import HuggingFaceRerankerConfig
from mem0.configs.rerankers.llm import LLMRerankerConfig
from mem0.configs.rerankers.sentence_transformer import SentenceTransformerRerankerConfig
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


@pytest.mark.parametrize("config_class", CONFIG_CLASSES)
@pytest.mark.parametrize("top_k", [-1, 0])
def test_nonpositive_top_k_is_rejected(config_class, top_k):
    with pytest.raises(ValidationError):
        config_class(top_k=top_k)


@pytest.mark.parametrize("config_class", CONFIG_CLASSES)
def test_none_and_positive_top_k_are_accepted(config_class):
    assert config_class(top_k=None).top_k is None
    assert config_class(top_k=3).top_k == 3


def test_llm_reranker_rejects_nonpositive_top_k_before_creating_llm(mock_llm):
    mock_factory, _ = mock_llm

    with pytest.raises(ValidationError):
        LLMReranker({"top_k": -1})

    mock_factory.create.assert_not_called()


def test_llm_reranker_applies_valid_top_k(mock_llm):
    _, mock_llm_instance = mock_llm
    mock_llm_instance.generate_response.side_effect = ["0.2", "0.9", "0.5"]

    reranker = LLMReranker({"top_k": 2})
    documents = [{"memory": "a"}, {"memory": "b"}, {"memory": "c"}]

    results = reranker.rerank("query", documents)

    assert len(results) == 2
    assert results[0]["rerank_score"] == 0.9
    assert results[1]["rerank_score"] == 0.5
