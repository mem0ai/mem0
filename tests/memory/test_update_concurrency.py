import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from mem0.memory.main import AsyncMemory, Memory
from mem0.memory.storage import SQLiteManager


class AtomicStore:
    """Atomic backend operations; the interleaving occurs in Memory's read/modify/write."""

    def __init__(self):
        self.payload = {"data": "original", "created_at": "2026-12-08T00:00:00+00:00", "user_id": "user"}
        self.vector = [1.0, 0.0]
        self.guard = Lock()
        self.read = Event()
        self.attempted = Event()
        self.finished = Event()
        self.pause = True

    def get(self, vector_id):
        with self.guard:
            snapshot = deepcopy(self.payload)
            pause = self.pause
            self.pause = False
        if pause:
            self.read.set()
            assert self.attempted.wait(5)
            self.finished.wait(0.3)
        return SimpleNamespace(id=vector_id, payload=snapshot)

    def update(self, vector_id, vector, payload):
        with self.guard:
            self.payload = deepcopy(payload)
            self.vector = deepcopy(vector)
        return True


def make_memory(cls):
    # Construct the real class, replacing only its external factories and side effects.
    with (
        patch("mem0.memory.main.EmbedderFactory.create"),
        patch("mem0.memory.main.VectorStoreFactory.create"),
        patch("mem0.memory.main.LlmFactory.create"),
        patch("mem0.memory.main.SQLiteManager"),
        patch("mem0.memory.main.capture_event"),
        patch("mem0.memory.main.setup_config"),
    ):
        memory = cls()
    memory.db.close()
    memory.db = SQLiteManager()
    memory.vector_store = AtomicStore()
    memory.embedding_model = Mock()
    memory.embedding_model.embed.side_effect = lambda text, *a, **kw: (
        [0.0, 1.0] if text == "changed" else [1.0, 0.0]
    )
    if cls is Memory:
        memory._remove_memory_from_entity_store = Mock()
        memory._link_entities_for_memory = Mock()
    else:
        memory._remove_memory_from_entity_store = no_notice
        memory._link_entities_for_memory = no_notice
    return memory


async def no_notice(*args):
    pass


@pytest.mark.parametrize("cls", [Memory, AsyncMemory], ids=["sync", "async"])
def test_metadata_update_preserves_concurrent_text_and_history(cls):
    memory = make_memory(cls)
    store = memory.vector_store

    def full():
        assert store.read.wait(5)
        store.attempted.set()
        try:
            memory.update("memory", text="changed")
        finally:
            store.finished.set()

    async def run_async():
        partial = asyncio.create_task(memory.update("memory", metadata={"label": "new"}))
        assert await asyncio.to_thread(store.read.wait, 5)

        async def complete():
            store.attempted.set()
            try:
                await memory.update("memory", text="changed")
            finally:
                store.finished.set()

        await asyncio.gather(partial, complete())

    with (
        patch("mem0.memory.main.capture_event"),
        patch("mem0.memory.main.display_first_run_notice"),
        patch("mem0.memory.main.display_first_run_notice_async", new=no_notice),
        patch("mem0.memory.main.lemmatize_for_bm25", side_effect=lambda text: text),
    ):
        try:
            if cls is Memory:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    partial = pool.submit(memory.update, "memory", metadata={"label": "new"})
                    complete = pool.submit(full)
                    partial.result(10)
                    complete.result(10)
            else:
                asyncio.run(run_async())
            assert store.payload["data"] == "changed"
            assert store.payload["label"] == "new"
            assert store.vector == [0.0, 1.0]
            history = memory.db.get_history("memory")
            assert len(history) == 2
            assert {(entry["old_memory"], entry["new_memory"]) for entry in history} == {
                ("original", "original"),
                ("original", "changed"),
            }
        finally:
            memory.db.close()


@pytest.mark.parametrize("cls", [Memory, AsyncMemory], ids=["sync", "async"])
def test_failed_update_releases_lock(cls):
    memory = make_memory(cls)
    memory.vector_store = Mock()
    memory.vector_store.get.side_effect = RuntimeError("unavailable")

    async def run_async():
        with pytest.raises(RuntimeError, match="unavailable"):
            await memory._update_memory("memory", "changed", {"changed": [0.0, 1.0]})
        memory.vector_store.get.side_effect = None
        memory.vector_store.get.return_value = None
        with pytest.raises(ValueError, match="not found"):
            await asyncio.wait_for(memory._update_memory("memory", "changed", {}), 5)

    try:
        if cls is AsyncMemory:
            asyncio.run(run_async())
        else:
            with pytest.raises(RuntimeError, match="unavailable"):
                memory._update_memory("memory", "changed", {})
            memory.vector_store.get.side_effect = None
            memory.vector_store.get.return_value = None
            with ThreadPoolExecutor(max_workers=1) as pool:
                with pytest.raises(ValueError, match="not found"):
                    pool.submit(memory._update_memory, "memory", "changed", {}).result(5)
    finally:
        memory.db.close()


@pytest.mark.parametrize("cls", [Memory, AsyncMemory], ids=["sync", "async"])
def test_different_memory_ids_can_update_concurrently(cls):
    memory = make_memory(cls)
    memory.vector_store = Mock()
    entered = Event()
    other_done = Event()

    def get(vector_id):
        if vector_id == "first":
            entered.set()
            assert other_done.wait(5)
        return SimpleNamespace(payload={"data": "original", "created_at": None})

    memory.vector_store.get.side_effect = get

    def second():
        assert entered.wait(5)
        try:
            memory._update_memory("second", "changed", {"changed": [0.0, 1.0]})
        finally:
            other_done.set()

    async def run_async():
        first = asyncio.create_task(memory._update_memory("first", "changed", {"changed": [0.0, 1.0]}))
        assert await asyncio.to_thread(entered.wait, 5)
        try:
            await asyncio.wait_for(memory._update_memory("second", "changed", {"changed": [0.0, 1.0]}), 5)
        finally:
            other_done.set()
        await first

    with patch("mem0.memory.main.lemmatize_for_bm25", side_effect=lambda text: text):
        try:
            if cls is AsyncMemory:
                asyncio.run(run_async())
            else:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first = pool.submit(memory._update_memory, "first", "changed", {"changed": [0.0, 1.0]})
                    other = pool.submit(second)
                    first.result(10)
                    other.result(10)
            assert len(memory.db.get_history("first")) == 1
            assert len(memory.db.get_history("second")) == 1
        finally:
            other_done.set()
            memory.db.close()


def test_async_cancellation_waits_for_inflight_write_before_unlocking():
    memory = make_memory(AsyncMemory)
    store = memory.vector_store
    store.pause = False
    writing = Event()
    release = Event()
    second_read = Event()
    original_get = store.get
    original_update = store.update

    def get(vector_id):
        if writing.is_set():
            second_read.set()
        return original_get(vector_id)

    def update(vector_id, vector, payload):
        if payload["data"] == "changed" and "label" not in payload:
            writing.set()
            assert release.wait(5)
        return original_update(vector_id, vector, payload)

    store.get = get
    store.update = update

    async def run():
        first = asyncio.create_task(memory._update_memory("memory", "changed", {"changed": [0.0, 1.0]}))
        assert await asyncio.to_thread(writing.wait, 5)
        first.cancel()
        await asyncio.sleep(0)
        first.cancel()
        second = asyncio.create_task(memory._update_memory("memory", None, {}, {"label": "new"}))
        waiter = asyncio.create_task(memory._update_memory("memory", None, {}, {"cancelled": True}))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        try:
            assert not await asyncio.to_thread(second_read.wait, 0.1)
            assert not first.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(second, 5)

    with patch("mem0.memory.main.lemmatize_for_bm25", side_effect=lambda text: text):
        try:
            asyncio.run(run())
            assert store.payload["data"] == "changed"
            assert store.payload["label"] == "new"
            assert "cancelled" not in store.payload
            assert store.vector == [0.0, 1.0]
            assert len(memory.db.get_history("memory")) == 2
        finally:
            release.set()
            memory.db.close()
