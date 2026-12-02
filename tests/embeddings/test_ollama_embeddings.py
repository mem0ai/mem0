import builtins
import importlib
import sys
from unittest.mock import Mock, patch

import pytest
from ollama import ListResponse

from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings.ollama import OllamaEmbedding


@pytest.fixture
def mock_ollama_client():
    with patch("mem0.embeddings.ollama.Client") as mock_ollama:
        mock_client = Mock()
        mock_client.list.return_value = {"models": [{"name": "nomic-embed-text"}]}
        mock_ollama.return_value = mock_client
        yield mock_client


def test_embed_text(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    mock_response = {"embeddings": [[0.1, 0.2, 0.3, 0.4, 0.5]]}
    mock_ollama_client.embed.return_value = mock_response

    text = "Sample text to embed."
    embedding = embedder.embed(text)

    mock_ollama_client.embed.assert_called_once_with(model="nomic-embed-text", input=text)

    assert embedding == [0.1, 0.2, 0.3, 0.4, 0.5]


def test_ensure_model_exists(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    mock_ollama_client.pull.assert_not_called()

    mock_ollama_client.list.return_value = {"models": []}

    embedder._ensure_model_exists()

    mock_ollama_client.pull.assert_called_once_with("nomic-embed-text")


def test_ensure_model_exists_normalizes_latest_tag(mock_ollama_client):
    """Model 'nomic-embed-text' should match 'nomic-embed-text:latest' from ollama list."""
    mock_ollama_client.list.return_value = {"models": [{"name": "nomic-embed-text:latest"}]}
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    OllamaEmbedding(config)

    mock_ollama_client.pull.assert_not_called()


@pytest.mark.parametrize("model_key", ["name", "model"])
def test_ensure_model_exists_normalizes_latest_tag_after_registry_port(mock_ollama_client, model_key):
    model = "localhost:5000/team/embed"
    mock_ollama_client.list.return_value = {"models": [{model_key: f"{model}:latest"}]}

    OllamaEmbedding(BaseEmbedderConfig(model=model))

    mock_ollama_client.pull.assert_not_called()


@pytest.mark.parametrize("tag", ["latest", "v2"])
def test_ensure_model_exists_preserves_explicit_tag_after_registry_port(mock_ollama_client, tag):
    model = f"localhost:5000/team/embed:{tag}"
    mock_ollama_client.list.return_value = ListResponse(models=[{"model": model}])

    OllamaEmbedding(BaseEmbedderConfig(model=model))

    mock_ollama_client.pull.assert_not_called()


def test_ensure_model_exists_pulls_missing_tag_after_registry_port(mock_ollama_client):
    mock_ollama_client.list.return_value = ListResponse(models=[{"model": "localhost:5000/team/embed:v1"}])

    OllamaEmbedding(BaseEmbedderConfig(model="localhost:5000/team/embed:v2"))

    mock_ollama_client.pull.assert_called_once_with("localhost:5000/team/embed:v2")


def test_embed_empty_response_raises(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    mock_ollama_client.embed.return_value = {"embeddings": []}

    with pytest.raises(ValueError, match="returned no embeddings"):
        embedder.embed("some text")


def test_embed_batch_single_call(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    mock_response = {"embeddings": [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6], [0.7, 0.8, 0.9]]}
    mock_ollama_client.embed.return_value = mock_response

    texts = ["First text.", "Second text.", "Third text."]
    embeddings = embedder.embed_batch(texts)

    mock_ollama_client.embed.assert_called_once_with(model="nomic-embed-text", input=texts)
    assert embeddings == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6], [0.7, 0.8, 0.9]]


def test_embed_batch_empty_list(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    result = embedder.embed_batch([])

    assert result == []
    mock_ollama_client.embed.assert_not_called()


def test_embed_batch_count_mismatch_raises(mock_ollama_client):
    config = BaseEmbedderConfig(model="nomic-embed-text", embedding_dims=512)
    embedder = OllamaEmbedding(config)

    mock_ollama_client.embed.return_value = {"embeddings": [[0.1, 0.2, 0.3]]}

    with pytest.raises(ValueError, match="returned 1 embeddings for 2 texts"):
        embedder.embed_batch(["first text", "second text"])


def test_missing_ollama_raises_actionable_import_error(monkeypatch):
    """Missing ollama raises a catchable ImportError naming the install command, never input()/sys.exit()."""
    monkeypatch.delitem(sys.modules, "mem0.embeddings.ollama", raising=False)
    monkeypatch.delitem(sys.modules, "ollama", raising=False)

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "ollama":
            raise ImportError("No module named 'ollama'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with patch("builtins.input") as mock_input, patch("sys.exit") as mock_exit:
        with pytest.raises(ImportError, match="pip install ollama"):
            importlib.import_module("mem0.embeddings.ollama")

    mock_input.assert_not_called()
    mock_exit.assert_not_called()
