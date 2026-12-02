import json
from unittest.mock import Mock, patch

import openai._base_client as base_client
import pytest
from openai import DefaultHttpxClient, OpenAI

from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings.openai import OpenAIEmbedding


@pytest.mark.parametrize("operation", ["embed", "embed_batch"])
@pytest.mark.parametrize("embedding_dims", [None, 64])
def test_reused_config_preserves_explicit_dimensions_in_sdk_requests(operation, embedding_dims):
    sdk_httpx = getattr(base_client, "httpx2", None) or getattr(base_client, "httpx")
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        return sdk_httpx.Response(
            200,
            json={
                "object": "list",
                "model": "text-embedding-3-small",
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1] * body.get("dimensions", 1536)}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    config = BaseEmbedderConfig(api_key="test-key", embedding_dims=embedding_dims)
    transport = sdk_httpx.MockTransport(handle)
    with OpenAI(api_key="test-key", http_client=DefaultHttpxClient(transport=transport)) as client:
        with patch("mem0.embeddings.openai.OpenAI", return_value=client):
            for _ in range(2):
                embedder = OpenAIEmbedding(config)
                getattr(embedder, operation)("hello" if operation == "embed" else ["hello"])

    assert len(requests) == 2
    for request in requests:
        if embedding_dims is None:
            assert "dimensions" not in request
        else:
            assert request["dimensions"] == embedding_dims


def test_provider_defaults_do_not_mutate_caller_config():
    config = BaseEmbedderConfig()
    with patch("mem0.embeddings.openai.OpenAI", return_value=Mock()):
        embedder = OpenAIEmbedding(config)

    assert config.model is None
    assert config.embedding_dims is None
    assert embedder.config.model == "text-embedding-3-small"
    assert embedder.config.embedding_dims == 1536


def test_runtime_http_client_is_preserved_without_deep_copy():
    config = BaseEmbedderConfig(http_client_proxies="http://localhost:8080")
    try:
        with patch("mem0.embeddings.openai.OpenAI", return_value=Mock()):
            embedder = OpenAIEmbedding(config)
        assert embedder.config.http_client is config.http_client
    finally:
        config.http_client.close()
