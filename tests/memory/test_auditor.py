import asyncio
from types import SimpleNamespace

import pytest

from mem0.memory.auditor import audit_records, records_from_vector_rows
from mem0.memory.storage import SQLiteManager


def record(memory_id, **payload):
    payload.setdefault("user_id", "u1")
    payload.setdefault("data", f"memory {memory_id}")
    return {"id": memory_id, "payload": payload}


def kinds(report):
    return [(item.kind, item.memory_id) for item in report.inconsistencies]


def test_clean_scope_reports_ok():
    report = audit_records(
        [record("a", hash="h1"), record("b", hash="h2")],
        scope={"user_id": "u1"},
        history_state={"a": {"event": "ADD", "is_deleted": False}, "b": {"event": "UPDATE", "is_deleted": False}},
    )
    assert report.ok
    assert report.summary == {"total": 0}
    assert report.scanned_memories == 2
    assert report.to_dict()["ok"] is True


def test_orphaned_vector_and_deleted_but_present():
    report = audit_records(
        [record("orphan", hash="h1"), record("zombie", hash="h2")],
        scope={"user_id": "u1"},
        history_state={"zombie": {"event": "DELETE", "is_deleted": True}},
    )
    assert kinds(report) == [("deleted_but_present", "zombie"), ("orphaned_vector", "orphan")]
    assert report.summary == {"total": 2, "deleted_but_present": 1, "orphaned_vector": 1}


def test_duplicate_logical_memory_same_scope_and_hash():
    report = audit_records(
        [record("b", hash="same"), record("a", hash="same"), record("c", hash="same", user_id="u2")],
        scope={"user_id": "u1"},
    )
    duplicates = [item for item in report.inconsistencies if item.kind == "duplicate_logical_memory"]
    assert len(duplicates) == 1
    assert duplicates[0].memory_id == "a"
    assert duplicates[0].related_ids == ("b",)


def test_duplicate_logical_memory_falls_back_to_content_hash():
    report = audit_records(
        [record("a", data="likes tea"), record("b", data="likes tea")],
        scope={"user_id": "u1"},
    )
    assert ("duplicate_logical_memory", "a") in kinds(report)


def test_missing_and_mismatched_scope():
    report = audit_records(
        [
            {"id": "no-scope", "payload": {"data": "x", "hash": "h1"}},
            record("wrong-user", user_id="u2", hash="h2"),
        ],
        scope={"user_id": "u1"},
    )
    assert kinds(report) == [("missing_scope", "no-scope"), ("scope_mismatch", "wrong-user")]


def test_duplicate_and_missing_ids():
    report = audit_records(
        [record("a", hash="h1"), record("a", hash="h2"), {"id": None, "payload": {"user_id": "u1"}}],
        scope={"user_id": "u1"},
    )
    assert ("duplicate_memory_id", "a") in kinds(report)
    assert ("missing_id", "") in kinds(report)


def test_history_checks_skipped_without_history_state():
    report = audit_records([record("a", hash="h1")], scope={"user_id": "u1"})
    assert report.ok
    assert "orphaned_vector" not in report.checks_run


def test_orphaned_history_ids_reported():
    report = audit_records(
        [record("a", hash="h1")],
        scope={"user_id": "u1"},
        history_state={"a": {"event": "ADD", "is_deleted": False}},
        orphaned_history_ids=["gone"],
    )
    assert kinds(report) == [("orphaned_history", "gone")]


def test_report_never_contains_memory_content():
    report = audit_records(
        [record("a", data="secret content", hash="h1"), record("b", data="secret content", hash="h1")],
        scope={"user_id": "u1"},
    )
    assert "secret content" not in str(report.to_dict())


def test_records_from_vector_rows_objects_and_dicts():
    rows = [
        SimpleNamespace(id="a", payload={"user_id": "u1"}),
        {"id": "b", "payload": {"user_id": "u1"}},
        SimpleNamespace(id="c", payload=None),
    ]
    assert records_from_vector_rows(rows) == [
        {"id": "a", "payload": {"user_id": "u1"}},
        {"id": "b", "payload": {"user_id": "u1"}},
        {"id": "c", "payload": {}},
    ]


def test_get_history_state_latest_event_wins():
    db = SQLiteManager(":memory:")
    db.add_history("a", None, "one", "ADD")
    db.add_history("a", "one", "two", "UPDATE")
    db.add_history("b", None, "x", "ADD")
    db.add_history("b", "x", None, "DELETE", is_deleted=1)
    assert db.get_history_state() == {
        "a": {"event": "UPDATE", "is_deleted": False},
        "b": {"event": "DELETE", "is_deleted": True},
    }
    db.close()


class FakeVectorStore:
    def __init__(self, rows):
        self.rows = rows

    def list(self, filters=None, top_k=None):
        return [self.rows[:top_k]]

    def get(self, vector_id):
        return next((row for row in self.rows if row.id == vector_id), None)


def make_memory(cls, rows, db):
    memory = cls.__new__(cls)
    memory.vector_store = FakeVectorStore(rows)
    memory.db = db
    return memory


def seeded_db():
    db = SQLiteManager(":memory:")
    db.add_history("kept", None, "x", "ADD")
    db.add_history("gone", None, "y", "ADD")
    db.add_history("deleted", None, "z", "ADD")
    db.add_history("deleted", "z", None, "DELETE", is_deleted=1)
    return db


def test_memory_audit_consistency_end_to_end():
    from mem0.memory.main import Memory

    rows = [
        SimpleNamespace(id="kept", payload={"user_id": "u1", "data": "x", "hash": "h1"}),
        SimpleNamespace(id="orphan", payload={"user_id": "u1", "data": "y", "hash": "h2"}),
    ]
    memory = make_memory(Memory, rows, seeded_db())
    report = memory.audit_consistency(filters={"user_id": "u1"}, check_orphaned_history=True)
    assert kinds(report) == [("orphaned_history", "gone"), ("orphaned_vector", "orphan")]
    assert report.truncated is False


def test_memory_audit_consistency_requires_scope_and_valid_batch():
    from mem0.memory.main import Memory

    memory = make_memory(Memory, [], seeded_db())
    with pytest.raises(ValueError, match="at least one of"):
        memory.audit_consistency(filters={})
    with pytest.raises(ValueError, match="batch_size"):
        memory.audit_consistency(filters={"user_id": "u1"}, batch_size=0)


def test_memory_audit_consistency_truncated_flag():
    from mem0.memory.main import Memory

    rows = [SimpleNamespace(id=str(i), payload={"user_id": "u1", "hash": f"h{i}"}) for i in range(3)]
    memory = make_memory(Memory, rows, SQLiteManager(":memory:"))
    report = memory.audit_consistency(filters={"user_id": "u1"}, batch_size=2, check_history=False)
    assert report.scanned_memories == 2
    assert report.truncated is True


def test_async_memory_audit_consistency():
    from mem0.memory.main import AsyncMemory

    rows = [SimpleNamespace(id="kept", payload={"user_id": "u1", "data": "x", "hash": "h1"})]
    memory = make_memory(AsyncMemory, rows, seeded_db())
    report = asyncio.run(memory.audit_consistency(filters={"user_id": "u1"}))
    assert report.ok
    assert report.scanned_memories == 1
