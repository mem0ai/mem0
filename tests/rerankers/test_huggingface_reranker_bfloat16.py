from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import torch
from torch import nn

from mem0.configs.rerankers.huggingface import HuggingFaceRerankerConfig
from mem0.reranker.huggingface_reranker import HuggingFaceReranker


class _BFloat16Scorer(nn.Module):
    def forward(self, input_ids=None, **kwargs):
        # Score the second document ("train") higher than the first ("lunch")
        scores = torch.tensor([[-2.0], [3.0]], dtype=torch.bfloat16)
        return SimpleNamespace(logits=scores)


def test_huggingface_reranker_handles_bfloat16_logits():
    mock_tokenizer = MagicMock()
    mock_tokenizer.return_value = {"input_ids": torch.tensor([[1, 2], [3, 4]])}
    # Support .to(device) on tokenizer output
    mock_batch = MagicMock()
    mock_batch.to.return_value = {"input_ids": torch.tensor([[1, 2], [3, 4]])}
    mock_tokenizer.return_value = mock_batch

    with (
        patch("mem0.reranker.huggingface_reranker.AutoTokenizer.from_pretrained", return_value=mock_tokenizer),
        patch("mem0.reranker.huggingface_reranker.AutoModelForSequenceClassification.from_pretrained", return_value=_BFloat16Scorer()),
    ):
        reranker = HuggingFaceReranker(HuggingFaceRerankerConfig(device="cpu", top_k=1))
        docs = [
            {"id": "1", "memory": "Lunch is at noon"},
            {"id": "2", "memory": "The train leaves at six"},
        ]
        results = reranker.rerank("When does the train leave?", docs, top_k=1)

    assert len(results) == 1
    assert results[0]["id"] == "2"
    assert results[0]["memory"] == "The train leaves at six"
    assert results[0]["rerank_score"] > 0.5
