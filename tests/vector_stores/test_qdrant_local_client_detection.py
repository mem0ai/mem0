"""Regression tests for #7527: shared local Qdrant client must stay local."""

from unittest.mock import patch

from qdrant_client import QdrantClient

from mem0.vector_stores.qdrant import Qdrant


def _create_col_without_server(store, dims, on_disk):
    # Exercise the real index-creation guard without requiring a running server.
    store._create_filter_indexes()


def test_supplied_local_client_is_detected_as_local():
    client = QdrantClient(":memory:")
    with (
        patch.object(Qdrant, "create_col", autospec=True, side_effect=_create_col_without_server),
        patch.object(client, "create_payload_index") as create_index,
    ):
        store = Qdrant(
            collection_name="memories",
            embedding_model_dims=2,
            client=client,
        )

    assert store.is_local is True
    assert store._local is True
    create_index.assert_not_called()


def test_explicit_path_still_marks_store_local():
    with patch.object(Qdrant, "create_col", autospec=True, side_effect=_create_col_without_server):
        store = Qdrant(
            collection_name="memories",
            embedding_model_dims=2,
            path=":memory:",
        )

    assert store.is_local is True
    assert store._local is True
