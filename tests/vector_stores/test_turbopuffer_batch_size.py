from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from mem0.configs.vector_stores.turbopuffer import TurbopufferConfig
from mem0.utils.factory import VectorStoreFactory
from mem0.vector_stores.turbopuffer import TurbopufferDB


@pytest.mark.parametrize("batch_size", [0, -1, -100])
def test_config_rejects_nonpositive_batch_size(batch_size):
    with pytest.raises(ValidationError, match="batch_size"):
        TurbopufferConfig(api_key="test-key", batch_size=batch_size)


@pytest.mark.parametrize("batch_size", [0, -1, -100])
def test_direct_constructor_rejects_nonpositive_batch_before_sdk_creation(batch_size):
    with patch("mem0.vector_stores.turbopuffer.TurbopufferClient") as client:
        with pytest.raises(ValueError, match="batch_size"):
            TurbopufferDB("memories", 2, api_key="test-key", batch_size=batch_size)

    client.assert_not_called()


@pytest.mark.parametrize("batch_size", [1, 2, 100])
def test_positive_config_batches_preserve_all_rows(batch_size):
    config = TurbopufferConfig(api_key="test-key", embedding_model_dims=2, batch_size=batch_size)
    namespace = Mock()
    with patch("mem0.vector_stores.turbopuffer.TurbopufferClient") as client:
        client.return_value.namespace.return_value = namespace
        store = VectorStoreFactory.create("turbopuffer", config)
        store.insert([[0.1, 0.2]] * 5, [{"data": f"text-{i}"} for i in range(5)], [f"id-{i}" for i in range(5)])

    batches = [call.kwargs["upsert_rows"] for call in namespace.write.call_args_list]
    assert all(1 <= len(batch) <= batch_size for batch in batches)
    assert [row["id"] for batch in batches for row in batch] == [f"id-{i}" for i in range(5)]
