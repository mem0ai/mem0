from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

pytest.importorskip("turbopuffer", reason="turbopuffer not installed")

from mem0.configs.vector_stores.turbopuffer import TurbopufferConfig
from mem0.vector_stores.turbopuffer import TurbopufferDB


@pytest.mark.parametrize("batch_size", [-1, 0])
def test_config_rejects_nonpositive_batch_size(batch_size):
    with pytest.raises(ValidationError):
        TurbopufferConfig(api_key="test-key", batch_size=batch_size)


def test_config_accepts_default_and_positive_batch_size():
    assert TurbopufferConfig(api_key="test-key").batch_size == 100
    assert TurbopufferConfig(api_key="test-key", batch_size=5).batch_size == 5


@pytest.mark.parametrize("batch_size", [-1, 0])
def test_direct_constructor_rejects_nonpositive_batch_size(batch_size):
    with patch("mem0.vector_stores.turbopuffer.TurbopufferClient") as client:
        with pytest.raises(ValueError, match="batch_size"):
            TurbopufferDB(
                collection_name="memories",
                embedding_model_dims=2,
                api_key="test-key",
                batch_size=batch_size,
            )

        client.assert_not_called()


def test_positive_batch_size_writes_every_row():
    with patch("mem0.vector_stores.turbopuffer.TurbopufferClient") as client:
        namespace = MagicMock()
        client.return_value.namespace.return_value = namespace

        store = TurbopufferDB(
            collection_name="memories",
            embedding_model_dims=2,
            api_key="test-key",
            batch_size=2,
        )
        store.insert(
            [[0.1, 0.2], [0.3, 0.4], [0.5, 0.6]],
            [{"data": "a"}, {"data": "b"}, {"data": "c"}],
            ["1", "2", "3"],
        )

    assert namespace.write.call_count == 2
    written = sum(len(call.kwargs["upsert_rows"]) for call in namespace.write.call_args_list)
    assert written == 3
