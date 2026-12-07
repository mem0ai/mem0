import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, current_thread
from unittest.mock import Mock, patch

import pytest

from mem0.vector_stores.cassandra import CassandraDB


@pytest.fixture
def store_and_row():
    """Model atomic CQL statements at the driver boundary, without a live cluster."""
    session = Mock()
    session.prepare.side_effect = lambda query: " ".join(query.split())
    with patch("mem0.vector_stores.cassandra.Cluster") as cluster:
        cluster.return_value.connect.return_value = session
        store = CassandraDB(contact_points=["127.0.0.1"], embedding_model_dims=2)

    row = {"vector": [0.0, 0.0], "payload": json.dumps({"text": "original"})}
    row_lock = Lock()

    def execute(statement, parameters):
        assignments = statement.split(" SET ", 1)[1].split(" WHERE ", 1)[0].split(", ")
        columns = [assignment.split(" = ", 1)[0] for assignment in assignments]
        assert parameters[-1] == "memory-id"
        with row_lock:
            row.update(zip(columns, parameters[:-1]))

    session.execute.reset_mock()
    session.prepare.reset_mock()
    session.execute.side_effect = execute
    return store, row, execute


def test_concurrent_full_updates_keep_vector_and_payload_together(store_and_row):
    store, row, execute = store_and_row
    first_write = Event()
    second_finished = Event()
    first_thread = None
    first_statement = True

    def interleaved_execute(statement, parameters):
        nonlocal first_statement
        execute(statement, parameters)
        if current_thread() is first_thread and first_statement:
            first_statement = False
            first_write.set()
            assert second_finished.wait(timeout=5), "Second update did not finish"

    store.session.execute.side_effect = interleaved_execute

    def first_update():
        nonlocal first_thread
        first_thread = current_thread()
        store.update("memory-id", vector=[1.0, 0.0], payload={"text": "first"})

    def second_update():
        assert first_write.wait(timeout=5), "First update did not write"
        try:
            store.update("memory-id", vector=[0.0, 1.0], payload={"text": "second"})
        finally:
            second_finished.set()

    # Force the old implementation's order: first vector, second update, first payload.
    # With one statement per update, the second request instead replaces the whole pair.
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(first_update)
        second = executor.submit(second_update)
        first.result(timeout=10)
        second.result(timeout=10)

    assert (row["vector"], json.loads(row["payload"])) == ([0.0, 1.0], {"text": "second"})


@pytest.mark.parametrize(
    ("vector", "payload", "expected_vector", "expected_payload"),
    [
        ([1.0, 0.0], {"text": "updated"}, [1.0, 0.0], {"text": "updated"}),
        ([1.0, 0.0], None, [1.0, 0.0], {"text": "original"}),
        (None, {"text": "updated"}, [0.0, 0.0], {"text": "updated"}),
        (None, {}, [0.0, 0.0], {}),
        ([], None, [], {"text": "original"}),
        ([1.0, 0.0], {}, [1.0, 0.0], {}),
        (None, None, [0.0, 0.0], {"text": "original"}),
    ],
)
def test_update_preserves_optional_argument_behavior(store_and_row, vector, payload, expected_vector, expected_payload):
    store, row, _ = store_and_row

    store.update("memory-id", vector=vector, payload=payload)

    assert row["vector"] == expected_vector
    assert json.loads(row["payload"]) == expected_payload
    if vector is None and payload is None:
        store.session.prepare.assert_not_called()
        store.session.execute.assert_not_called()


@pytest.mark.parametrize("vector", [None, [1.0, 0.0]])
def test_unserializable_payload_does_not_write(store_and_row, vector):
    store, row, _ = store_and_row
    original = row.copy()

    with pytest.raises(TypeError):
        store.update("memory-id", vector=vector, payload={"unsupported": object()})

    assert row == original
    store.session.execute.assert_not_called()


@pytest.mark.parametrize("operation", ["prepare", "execute"])
def test_update_propagates_driver_errors(store_and_row, operation):
    store, row, _ = store_and_row
    original = row.copy()
    error = RuntimeError("Cassandra write failed")
    getattr(store.session, operation).side_effect = error

    with pytest.raises(RuntimeError) as raised:
        store.update("memory-id", vector=[1.0, 0.0], payload={"text": "updated"})

    assert raised.value is error
    assert row == original
    if operation == "prepare":
        store.session.execute.assert_not_called()
