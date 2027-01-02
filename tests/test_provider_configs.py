import pytest
from pydantic import ValidationError

from mem0.embeddings.configs import EmbedderConfig
from mem0.llms.configs import LlmConfig


def test_embedder_config_rejects_unsupported_provider_without_config():
    with pytest.raises(ValidationError, match="Unsupported embedding provider: unknown_provider"):
        EmbedderConfig(provider="unknown_provider")


def test_embedder_config_accepts_supported_provider_without_config():
    cfg = EmbedderConfig(provider="ollama")
    assert cfg.provider == "ollama"
    assert cfg.config == {}


def test_llm_config_rejects_unsupported_provider_without_config():
    with pytest.raises(ValidationError, match="Unsupported LLM provider: unknown_provider"):
        LlmConfig(provider="unknown_provider")


def test_llm_config_accepts_supported_provider_without_config():
    cfg = LlmConfig(provider="anthropic")
    assert cfg.provider == "anthropic"
    assert cfg.config == {}
