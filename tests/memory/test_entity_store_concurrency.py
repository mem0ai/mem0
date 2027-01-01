import asyncio
import threading
import time
from types import SimpleNamespace

from mem0.memory.main import AsyncMemory, Memory


class FakeEntityStore:
    def __init__(self, linked=()):
        self.linked = list(linked)
        self.deleted = False

    def _row(self):
        return SimpleNamespace(
            id="entity-1",
            payload={
                "data": "Alice",
                "entity_type": "person",
                "linked_memory_ids": list(self.linked),
                "user_id": "u1",
            },
        )

    def list(self, filters=None, top_k=10000):
        snapshot = list(self.linked)
        time.sleep(0.2)
        return [
            SimpleNamespace(
                id="entity-1",
                payload={
                    "data": "Alice",
                    "entity_type": "person",
                    "linked_memory_ids": snapshot,
                    "user_id": "u1",
                },
            )
        ]

    def search(self, *args, **kwargs):
        payload = self._row().payload
        time.sleep(0.2)
        return [SimpleNamespace(id="entity-1", score=0.99, payload=payload)]

    def update(self, vector_id, vector, payload):
        self.linked = list(payload["linked_memory_ids"])

    def insert(self, vectors, ids, payloads):
        self.linked = list(payloads[0]["linked_memory_ids"])

    def delete(self, vector_id):
        self.deleted = True
        self.linked = []


class FakeEmbedding:
    def embed(self, text, action=None):
        return [0.1, 0.2]


def _sync_memory(store):
    memory = Memory.__new__(Memory)
    memory._entity_store = store
    memory.embedding_model = FakeEmbedding()
    memory._entity_lock = threading.RLock()
    return memory


def test_concurrent_sync_upserts_do_not_lose_entity_links():
    store = FakeEntityStore()
    memory = _sync_memory(store)
    start = threading.Barrier(3)

    def add(memory_id):
        start.wait(timeout=5)
        memory._upsert_entity("Alice", "person", memory_id, {"user_id": "u1"})

    threads = [threading.Thread(target=add, args=(mid,)) for mid in ("m1", "m2")]
    for thread in threads:
        thread.start()
    start.wait(timeout=5)
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert set(store.linked) == {"m1", "m2"}


def test_sync_upsert_and_remove_are_serialized():
    store = FakeEntityStore(["m1", "m2"])
    memory = _sync_memory(store)
    start = threading.Barrier(3)

    def add():
        start.wait(timeout=5)
        memory._upsert_entity("Alice", "person", "m3", {"user_id": "u1"})

    def remove():
        start.wait(timeout=5)
        memory._remove_memory_from_entity_store("m1", {"user_id": "u1"})

    threads = [threading.Thread(target=add), threading.Thread(target=remove)]
    for thread in threads:
        thread.start()
    start.wait(timeout=5)
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert set(store.linked) == {"m2", "m3"}


def test_concurrent_async_upserts_do_not_lose_entity_links():
    async def run():
        store = FakeEntityStore()
        memory = AsyncMemory.__new__(AsyncMemory)
        memory._entity_store = store
        memory.embedding_model = FakeEmbedding()
        memory._entity_lock = asyncio.Lock()
        await asyncio.gather(
            memory._upsert_entity_async("Alice", "person", "m1", {"user_id": "u1"}),
            memory._upsert_entity_async("Alice", "person", "m2", {"user_id": "u1"}),
        )
        assert set(store.linked) == {"m1", "m2"}

    asyncio.run(run())
