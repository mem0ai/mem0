"""Regression tests for issue #8455.

``delete(memory_id)`` must also remove the message rows that fed the memory's
extraction. Otherwise the next ``add()`` re-sends the deleted content to the
LLM inside the "Last k Messages" section, and the deleted fact can be
extracted and saved again.

All tests stub the LLM and the embedder and use a local path-mode Qdrant
store, so they run offline with no API keys.
"""

import json
import os

import pytest

from mem0 import AsyncMemory, Memory

os.environ.setdefault("MEM0_TELEMETRY", "False")


@pytest.fixture(autouse=True)
def _isolate_mem0_home(tmp_path, monkeypatch):
    """Keep telemetry off and the shared ~/.mem0 store out of the tests.

    ``Memory.__init__`` always opens a telemetry vector store under
    ``mem0_dir`` (~/.mem0 by default) with an exclusive Qdrant local lock, so
    a second instance in the same process would raise. Redirecting the
    ``mem0_dir`` global used by ``main.py`` gives every test its own folder.
    """
    monkeypatch.setattr("mem0.memory.main.mem0_dir", str(tmp_path / "mem0_home"))
    monkeypatch.setattr("mem0.memory.telemetry.MEM0_TELEMETRY", False)


ADDRESS = "I live at 48 Larkspur Lane"
ADDRESS_MEMORY = "Lives at 48 Larkspur Lane"


def _make_memory(memory_cls, tmp_path):
    """Build a Memory/AsyncMemory wired to a throwaway Qdrant + SQLite store."""
    memory = memory_cls.from_config(
        {
            "llm": {"provider": "openai", "config": {"api_key": "unused"}},
            "embedder": {"provider": "openai", "config": {"api_key": "unused"}},
            "vector_store": {
                "provider": "qdrant",
                "config": {
                    "path": str(tmp_path / "qdrant"),
                    "collection_name": "mem",
                    "embedding_model_dims": 8,
                },
            },
            "history_db_path": str(tmp_path / "history.db"),
        }
    )
    memory.embedding_model.embed = lambda *a, **k: [0.1] * 8
    memory.embedding_model.embed_batch = lambda texts, *a, **k: [[0.1] * 8 for _ in texts]
    return memory


def _stub_llm(memory, extracted_per_call):
    """Queue one extraction result per LLM call and record every user prompt."""
    memory._queued_extractions = [list(batch) for batch in extracted_per_call]
    memory.prompts = []

    def fake_llm(messages, **kwargs):
        memory.prompts.append(messages[-1]["content"])
        texts = memory._queued_extractions.pop(0)
        return json.dumps({"memory": [{"id": "0", "text": text, "attributed_to": "user"} for text in texts]})

    memory.llm.generate_response = fake_llm


def _message_contents(memory):
    """All raw message rows currently stored, oldest first."""
    cur = memory.db.connection.execute("SELECT content FROM messages ORDER BY created_at, id")
    return [row[0] for row in cur.fetchall()]


def test_delete_removes_source_message_and_stops_resend(tmp_path):
    """The issue scenario: after delete(), the next add() must not re-see it."""
    memory = _make_memory(Memory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY], ["Likes green tea"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="alice")
    memory_id = memory.get_all(filters={"user_id": "alice"})["results"][0]["id"]

    memory.delete(memory_id)

    # The raw message row that produced the memory is gone.
    assert _message_contents(memory) == []

    # So the next extraction prompt cannot contain the deleted fact.
    memory.add([{"role": "user", "content": "Please forget my home address"}], user_id="alice")
    assert "48 Larkspur Lane" not in memory.prompts[-1]


def test_message_shared_with_surviving_memory_is_kept(tmp_path):
    """A row another memory still depends on is only dropped by the last owner."""
    memory = _make_memory(Memory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY, "Hates the cold"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="alice")
    results = memory.get_all(filters={"user_id": "alice"})["results"]
    ids_by_text = {r["memory"]: r["id"] for r in results}
    assert set(ids_by_text) == {ADDRESS_MEMORY, "Hates the cold"}

    # Deleting one of the two memories keeps the shared source row alive.
    memory.delete(ids_by_text["Hates the cold"])
    assert _message_contents(memory) == [ADDRESS]

    # Deleting the last owner removes it.
    memory.delete(ids_by_text[ADDRESS_MEMORY])
    assert _message_contents(memory) == []


def test_later_memory_does_not_block_source_cleanup(tmp_path):
    """A later add() must not inherit ownership of an earlier run's rows."""
    memory = _make_memory(Memory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY], ["Likes green tea"], ["Nothing new"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="bob")
    # This second run re-reads the address row from history while extracting
    # the tea fact — its memory must not claim ownership of the address row.
    memory.add([{"role": "user", "content": "I also like green tea"}], user_id="bob")

    ids_by_text = {r["memory"]: r["id"] for r in memory.get_all(filters={"user_id": "bob"})["results"]}
    memory.delete(ids_by_text[ADDRESS_MEMORY])

    contents = _message_contents(memory)
    assert all("Larkspur" not in c for c in contents)
    assert "I also like green tea" in contents

    # And the deleted fact stays out of the next extraction prompt while the
    # tea memory is still alive.
    memory.add([{"role": "user", "content": "Hello again"}], user_id="bob")
    assert "48 Larkspur Lane" not in memory.prompts[-1]


def test_raw_add_never_touches_history(tmp_path):
    """infer=False stores raw memories only; delete() has nothing to unlink."""
    memory = _make_memory(Memory, tmp_path)

    memory.add([{"role": "user", "content": "raw fact"}], user_id="carol", infer=False)
    assert _message_contents(memory) == []

    raw_id = memory.get_all(filters={"user_id": "carol"})["results"][0]["id"]
    memory.delete(raw_id)

    assert memory.get_all(filters={"user_id": "carol"})["results"] == []
    assert _message_contents(memory) == []


@pytest.mark.asyncio
async def test_async_delete_removes_source_message(tmp_path):
    """AsyncMemory must clean up source messages exactly like Memory."""
    memory = _make_memory(AsyncMemory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY], ["Likes green tea"]])

    added = await memory.add([{"role": "user", "content": ADDRESS}], user_id="alice")
    await memory.delete(added["results"][0]["id"])

    assert _message_contents(memory) == []

    await memory.add([{"role": "user", "content": "Please forget my home address"}], user_id="alice")
    assert "48 Larkspur Lane" not in memory.prompts[-1]
