"""Regression tests for issue #8455.

``delete(memory_id)`` must also remove the message rows that fed the memory's
extraction. Otherwise the next ``add()`` re-sends the deleted content to the
LLM inside the "Last k Messages" section, and the deleted fact can be
extracted and saved again.

Follow-up cases from the PR review: a fact restated in a later ``add()``
(hash dedup path) and a row shared by two memories must not let a deleted
fact come back either. A boundary test also pins the documented remaining
limitation: a message the LLM extracts *nothing* from records no ownership,
so its row survives ``delete()`` and still reaches the model in the next
request (observed with a real local model on the PR thread).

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


def test_shared_row_dies_with_either_owner(tmp_path):
    """A row that fed two memories must not outlive either of them.

    Deleting one of two memories extracted from the same message removes the
    shared row as well: its text contains the deleted fact and would
    otherwise re-enter the next extraction prompt. The surviving memory
    itself stays in the vector store.
    """
    memory = _make_memory(Memory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY, "Hates the cold"], ["Nothing new"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="alice")
    results = memory.get_all(filters={"user_id": "alice"})["results"]
    ids_by_text = {r["memory"]: r["id"] for r in results}
    assert set(ids_by_text) == {ADDRESS_MEMORY, "Hates the cold"}

    memory.delete(ids_by_text["Hates the cold"])

    # The shared source row is gone — it contains the deleted fact.
    assert _message_contents(memory) == []

    # The surviving memory is still retrievable.
    remaining = {r["memory"] for r in memory.get_all(filters={"user_id": "alice"})["results"]}
    assert remaining == {ADDRESS_MEMORY}

    # So the next extraction prompt cannot contain the deleted fact.
    memory.add([{"role": "user", "content": "Hello again"}], user_id="alice")
    assert "Hates the cold" not in memory.prompts[-1]


def test_repeated_fact_does_not_resurrect_after_delete(tmp_path):
    """PR review case: fact mentioned twice, then delete(), must stay gone.

    The second ``add()`` restates a fact whose memory already exists, so hash
    dedup drops it and the call returns before Phase 8 — the fix links the
    restated row to the stored memory so delete() removes it too.
    """
    memory = _make_memory(Memory, tmp_path)
    AGAIN = "Ship it to 48 Larkspur Lane please"
    _stub_llm(memory, [[ADDRESS_MEMORY], [ADDRESS_MEMORY], ["Likes tea"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="dave")
    assert memory.add([{"role": "user", "content": AGAIN}], user_id="dave")["results"] == []

    ids_by_text = {r["memory"]: r["id"] for r in memory.get_all(filters={"user_id": "dave"})["results"]}
    memory.delete(ids_by_text[ADDRESS_MEMORY])

    # Both restating rows are gone from history.
    assert all("Larkspur" not in c for c in _message_contents(memory))

    memory.add([{"role": "user", "content": "I like tea"}], user_id="dave")
    assert "48 Larkspur Lane" not in memory.prompts[-1]
    final = {r["memory"] for r in memory.get_all(filters={"user_id": "dave"})["results"]}
    assert final == {"Likes tea"}


def test_repeated_fact_does_not_resurrect_after_delete_all(tmp_path):
    """PR review case: fact mentioned twice, then delete_all(), must stay gone."""
    memory = _make_memory(Memory, tmp_path)
    AGAIN = "Ship it to 48 Larkspur Lane please"
    _stub_llm(memory, [[ADDRESS_MEMORY], [ADDRESS_MEMORY], ["Likes tea"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="erin")
    memory.add([{"role": "user", "content": AGAIN}], user_id="erin")
    memory.delete_all(user_id="erin")

    assert all("Larkspur" not in c for c in _message_contents(memory))

    memory.add([{"role": "user", "content": "I like tea"}], user_id="erin")
    assert "48 Larkspur Lane" not in memory.prompts[-1]
    final = {r["memory"] for r in memory.get_all(filters={"user_id": "erin"})["results"]}
    assert final == {"Likes tea"}


@pytest.mark.asyncio
async def test_async_repeated_fact_does_not_resurrect_after_delete(tmp_path):
    """AsyncMemory must handle restated facts exactly like Memory."""
    memory = _make_memory(AsyncMemory, tmp_path)
    AGAIN = "Ship it to 48 Larkspur Lane please"
    _stub_llm(memory, [[ADDRESS_MEMORY], [ADDRESS_MEMORY], ["Likes tea"]])

    await memory.add([{"role": "user", "content": ADDRESS}], user_id="dave")
    restated = await memory.add([{"role": "user", "content": AGAIN}], user_id="dave")
    assert restated["results"] == []

    results = (await memory.get_all(filters={"user_id": "dave"}))["results"]
    ids_by_text = {r["memory"]: r["id"] for r in results}
    await memory.delete(ids_by_text[ADDRESS_MEMORY])

    await memory.add([{"role": "user", "content": "I like tea"}], user_id="dave")
    assert "48 Larkspur Lane" not in memory.prompts[-1]
    final = {r["memory"] for r in (await memory.get_all(filters={"user_id": "dave"}))["results"]}
    assert final == {"Likes tea"}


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


def test_no_extraction_message_stays_in_context_after_delete(tmp_path):
    """Pins the documented remaining limitation from the PR description.

    A message the LLM extracts *nothing* from records no ownership, so
    ``delete()`` cannot remove its row. A deterministic stand-in that always
    re-extracts the fact never hits this path (the repeat hash-matches and is
    linked), but a real model may return no memories on a word-for-word
    repeat — then the row survives ``delete()`` and still reaches the model
    in the next request, even though no memory resurrects. If this behavior
    is ever fixed, this test should be updated to assert the row is gone.
    """
    memory = _make_memory(Memory, tmp_path)
    # Same fact extracted first; on the word-for-word repeat the model
    # extracts nothing at all.
    _stub_llm(memory, [[ADDRESS_MEMORY], [], ["Likes tea"]])

    memory.add([{"role": "user", "content": ADDRESS}], user_id="frank")
    memory.add([{"role": "user", "content": ADDRESS}], user_id="frank")
    ids_by_text = {r["memory"]: r["id"] for r in memory.get_all(filters={"user_id": "frank"})["results"]}
    memory.delete(ids_by_text[ADDRESS_MEMORY])

    # No memory resurrects — the deleted fact stays out of active memory.
    assert memory.get_all(filters={"user_id": "frank"})["results"] == []

    # But the never-owned repeat row remains in history...
    assert [c for c in _message_contents(memory) if "Larkspur" in c] == [ADDRESS]

    # ...and is still sent to the model in the next extraction request.
    memory.add([{"role": "user", "content": "I like tea"}], user_id="frank")
    assert "48 Larkspur Lane" in memory.prompts[-1]


@pytest.mark.asyncio
async def test_async_no_extraction_message_stays_in_context_after_delete(tmp_path):
    """AsyncMemory must show the same documented limitation as Memory."""
    memory = _make_memory(AsyncMemory, tmp_path)
    _stub_llm(memory, [[ADDRESS_MEMORY], [], ["Likes tea"]])

    await memory.add([{"role": "user", "content": ADDRESS}], user_id="gina")
    await memory.add([{"role": "user", "content": ADDRESS}], user_id="gina")
    results = (await memory.get_all(filters={"user_id": "gina"}))["results"]
    await memory.delete(results[0]["id"])

    assert (await memory.get_all(filters={"user_id": "gina"}))["results"] == []
    assert [c for c in _message_contents(memory) if "Larkspur" in c] == [ADDRESS]

    await memory.add([{"role": "user", "content": "I like tea"}], user_id="gina")
    assert "48 Larkspur Lane" in memory.prompts[-1]
