"""Regression tests for ``_safe_deepcopy_config``'s fallback clone.

When ``deepcopy`` fails (configs holding client instances, locks, sockets),
the dict-based fallback had two defects:

1. Sensitive fields (``api_key`` etc.) were redacted to ``None`` — but every
   consumer of this helper (``entity_store`` lazy init sync/async, the
   ``AsyncMemory`` telemetry store) builds a *real* vector store that needs
   credentials. The entity store was silently created with ``api_key=None``
   and its subsequent failures were swallowed as warnings.
2. A plain ``dict`` input (the normal runtime type of
   ``config.vector_store.config``) crashed with ``AttributeError`` because
   the fallback accessed ``config.__dict__``, which dicts don't have.

Telemetry never sends config contents (``capture_event`` reports class names
only), so redaction served no purpose here.
"""

import os
from typing import Optional
from unittest.mock import Mock, patch

import pytest
from pydantic import BaseModel, ConfigDict

from mem0.configs.base import MemoryConfig
from mem0.memory.main import Memory, _safe_deepcopy_config


class Undeepcopyable:
    """An object whose deepcopy always fails, like real SDK clients with locks."""

    def __deepcopy__(self, memo):
        raise TypeError("cannot deepcopy this object")


class FakeStoreConfig(BaseModel):
    """Minimal stand-in for a typed provider config holding a client + credentials."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    collection_name: str = "mem0"
    api_key: Optional[str] = None
    client: Optional[object] = None


def test_safe_deepcopy_config_preserves_credentials_when_deepcopy_fails():
    config = FakeStoreConfig(api_key="secret", client=Undeepcopyable())

    cloned = _safe_deepcopy_config(config)

    assert cloned.api_key == "secret"  # pre-fix: None (redacted by the fallback)


def test_safe_deepcopy_config_handles_dict_input_with_unpicklable_value():
    config = {"api_key": "secret", "client": Undeepcopyable()}

    cloned = _safe_deepcopy_config(config)

    # pre-fix: AttributeError: 'dict' object has no attribute '__dict__'
    assert cloned["api_key"] == "secret"


@pytest.fixture
def memory_instance():
    with (
        patch("mem0.utils.factory.EmbedderFactory") as mock_embedder,
        patch("mem0.memory.main.VectorStoreFactory") as mock_vector_store,
        patch("mem0.utils.factory.LlmFactory") as mock_llm,
        patch("mem0.memory.telemetry.capture_event"),
    ):
        os.environ["OPENAI_API_KEY"] = "123"
        with patch("openai.OpenAI"):
            mock_embedder.create.return_value = Mock()
            mock_vector_store.create.return_value = Mock()
            mock_llm.create.return_value = Mock()
            memory = Memory(MemoryConfig(version="v1.1"))

        # Hand the memory a typed config instance holding an unpicklable
        # client — the shape that makes deepcopy fail on the entity-store path.
        memory.config.vector_store.config = FakeStoreConfig(
            collection_name=memory.collection_name, api_key="secret", client=Undeepcopyable()
        )
        yield memory, mock_vector_store


def test_entity_store_config_keeps_api_key_when_deepcopy_fails(memory_instance):
    memory, mock_vector_store = memory_instance

    entity_store = memory.entity_store

    assert entity_store is mock_vector_store.create.return_value
    args, _kwargs = mock_vector_store.create.call_args
    entity_config = args[1]
    assert entity_config.api_key == "secret"  # pre-fix: None
