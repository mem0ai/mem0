import pytest

pytest.importorskip("langchain", reason="langchain is an optional extra")

from langchain.embeddings.base import Embeddings  # noqa: E402

from mem0.configs.embeddings.base import BaseEmbedderConfig  # noqa: E402
from mem0.embeddings.langchain import LangchainEmbedding  # noqa: E402


class DummyEmbeddings(Embeddings):
    def __init__(self):
        self.queries = []
        self.documents = []

    def embed_documents(self, texts):
        self.documents.extend(texts)
        return [[0.9, 0.8, 0.7] for _ in texts]

    def embed_query(self, text):
        self.queries.append(text)
        return [0.1, 0.2, 0.3]


def test_missing_model_raises():
    with pytest.raises(ValueError, match="`model` parameter is required"):
        LangchainEmbedding(BaseEmbedderConfig())


def test_model_that_is_not_an_embeddings_instance_raises():
    with pytest.raises(ValueError, match="`model` must be an instance of Embeddings"):
        LangchainEmbedding(BaseEmbedderConfig(model="text-embedding-3-small"))


def test_configured_model_instance_is_kept():
    model = DummyEmbeddings()

    assert LangchainEmbedding(BaseEmbedderConfig(model=model)).langchain_model is model


def test_embed_delegates_to_embed_query():
    model = DummyEmbeddings()
    embedder = LangchainEmbedding(BaseEmbedderConfig(model=model))

    assert embedder.embed("hello", "search") == [0.1, 0.2, 0.3]
    assert model.queries == ["hello"]


def test_omitted_memory_action_keeps_query_embedding():
    model = DummyEmbeddings()
    embedder = LangchainEmbedding(BaseEmbedderConfig(model=model))

    embedder.embed("hello")

    assert model.queries == ["hello"]


@pytest.mark.parametrize("memory_action", ["add", "update"])
def test_write_actions_use_document_embedding(memory_action):
    model = DummyEmbeddings()
    embedder = LangchainEmbedding(BaseEmbedderConfig(model=model))

    assert embedder.embed("hello", memory_action) == [0.9, 0.8, 0.7]
    assert model.documents == ["hello"]
    assert model.queries == []


def test_embed_batch_preserves_document_actions():
    model = DummyEmbeddings()
    embedder = LangchainEmbedding(BaseEmbedderConfig(model=model))

    assert embedder.embed_batch(["a", "b"]) == [[0.9, 0.8, 0.7], [0.9, 0.8, 0.7]]
    assert model.documents == ["a", "b"]
    assert model.queries == []


def test_embed_batch_preserves_search_action():
    model = DummyEmbeddings()
    embedder = LangchainEmbedding(BaseEmbedderConfig(model=model))

    assert embedder.embed_batch(["a", "b"], "search") == [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]]
    assert model.queries == ["a", "b"]
    assert model.documents == []
