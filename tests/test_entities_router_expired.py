"""The /entities listing must not count memories that have already expired.

GET /entities scans vector store payloads and tallies them per user, agent and
run. The memories endpoints hide expired memories by default, so counting them
here made the Entities page disagree with the Memories page for the same user:
a user with three live memories and eighty-five expired ones showed eighty-eight
on Entities and three on Memories.
"""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

# server/ modules use bare imports (from auth import ...), so the server
# directory itself must be importable, mirroring how it runs in Docker.
_SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "server")
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

from routers import entities as entities_router  # noqa: E402


class _Row:
    def __init__(self, payload):
        self.payload = payload


class _FakeVectorStore:
    def __init__(self, payloads):
        self._rows = [_Row(payload) for payload in payloads]

    def list(self, top_k=None):
        return [self._rows]


class _FakeMemory:
    def __init__(self, payloads):
        self.vector_store = _FakeVectorStore(payloads)


def _payload(user_id, *, expiration_date=None, created_at="2026-12-01T00:00:00Z",
             updated_at=None):
    payload = {"data": "a memory", "user_id": user_id, "created_at": created_at}
    if updated_at is not None:
        payload["updated_at"] = updated_at
    if expiration_date is not None:
        payload["expiration_date"] = expiration_date
    return payload


def _patch_memory(monkeypatch, payloads):
    monkeypatch.setattr(
        entities_router, "get_memory_instance", lambda: _FakeMemory(payloads)
    )


def _entity(entities, entity_id):
    return next(entity for entity in entities if entity.id == entity_id)


def test_expired_memories_are_not_counted(monkeypatch):
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    payloads = [
        *[_payload("quinn", expiration_date=yesterday) for _ in range(3)],
        _payload("quinn"),
    ]
    _patch_memory(monkeypatch, payloads)

    quinn = _entity(entities_router.list_entities(_auth=None), "quinn")

    assert quinn.total_memories == 1


def test_memories_expiring_today_are_still_counted(monkeypatch):
    today = datetime.now(timezone.utc).date().isoformat()
    payloads = [_payload("quinn", expiration_date=today)]
    _patch_memory(monkeypatch, payloads)

    quinn = _entity(entities_router.list_entities(_auth=None), "quinn")

    assert quinn.total_memories == 1


def test_activity_dates_ignore_expired_memories(monkeypatch):
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    payloads = [
        _payload("quinn", expiration_date=yesterday,
                 created_at="2026-12-01T00:00:00Z",
                 updated_at="2026-12-10T00:00:00Z"),
        _payload("quinn", created_at="2026-11-01T00:00:00Z",
                 updated_at="2026-11-20T00:00:00Z"),
    ]
    _patch_memory(monkeypatch, payloads)

    quinn = _entity(entities_router.list_entities(_auth=None), "quinn")

    assert quinn.total_memories == 1
    assert quinn.created_at == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert quinn.updated_at == datetime(2026, 11, 20, tzinfo=timezone.utc)


def test_entities_without_expiration_are_unaffected(monkeypatch):
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    payloads = [
        _payload("quinn", expiration_date=yesterday),
        _payload("alice", created_at="2026-12-02T00:00:00Z"),
        {"data": "no entity id", "created_at": "2026-12-03T00:00:00Z"},
    ]
    _patch_memory(monkeypatch, payloads)

    entities = entities_router.list_entities(_auth=None)

    assert [entity.id for entity in entities] == ["alice"]
