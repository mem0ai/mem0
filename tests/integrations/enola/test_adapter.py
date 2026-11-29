import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola.adapter import CodeMemory, Enola, IntegrationError

STAMP = {
    "id": "a" * 32,
    "repo": "payments",
    "name": "billing.retry",
    "body_hash": "sha256:original",
    "inner_hash": "sha256:inner",
}


class FakeEnola:
    anchor_symbols = Enola.anchor_symbols

    def __init__(self):
        self.anchors = [{"at": "billing.py:2", "file": "billing.py", "stamp": copy.deepcopy(STAMP)}]
        self.status = "current"
        self.calls = []
        self.receipt = {"snapshot_id": "snapshot-1", "git": {"commit": "abc", "dirty": False}, "quality": {}}
        self.nodes = [{"id": STAMP["id"], "name": STAMP["name"], "depth": 0}]

    def refresh(self):
        return self.receipt

    def anchor(self, locations):
        return copy.deepcopy(self.anchors)

    def locate(self, *, stamps=None, names=None):
        if names:
            symbols = [{**anchor["stamp"], "file": anchor["file"], "line": 2} for anchor in self.anchors]
            return {"names": [{"name": name, "symbols": copy.deepcopy(symbols)} for name in names]}
        self.calls.append(stamps)
        return {"stamps": [{"stamp": stamp, "status": self.status} for stamp in stamps]}

    def neighborhood(self, locations, **kwargs):
        return {
            "nodes": self.nodes,
            "edges": [],
            "snapshot_id": self.receipt["snapshot_id"],
            "stats": {"truncated": False},
        }


class FakeMemory:
    def __init__(self):
        self.items = []
        self.add_count = 0
        self.fail_after_write = False
        self.drop_metadata = False
        self.fail_before_write = False

    def add(self, text, *, user_id, metadata, infer):
        assert infer is False
        self.add_count += 1
        if self.fail_before_write:
            raise TimeoutError("not confirmed")
        item = {"id": str(self.add_count), "memory": text, "user_id": user_id, "metadata": copy.deepcopy(metadata)}
        if self.drop_metadata:
            item["metadata"].pop("enola_anchors")
        self.items.append(item)
        if self.fail_after_write:
            raise TimeoutError("write succeeded but response was lost")
        return {"results": [{"id": item["id"]}]}

    def get_all(self, *, filters, top_k):
        def matches(item):
            values = {**item["metadata"], "user_id": item["user_id"]}
            return all(values.get(key) == value for key, value in filters.items())

        return {"results": copy.deepcopy([item for item in self.items if matches(item)][:top_k])}

    def search(self, query, *, filters, top_k):
        return self.get_all(filters=filters, top_k=top_k)

    def get(self, memory_id):
        return next((copy.deepcopy(item) for item in self.items if item["id"] == memory_id), None)


class AdapterTests(unittest.TestCase):
    def test_freshness_guard_keeps_the_existing_io_budget(self):
        budgets = []
        for expected in (None, "snapshot-1"):
            with (
                patch.object(self.enola, "refresh", wraps=self.enola.refresh) as refresh,
                patch.object(self.enola, "anchor", wraps=self.enola.anchor) as anchor,
                patch.object(self.memory, "get_all", wraps=self.memory.get_all) as reads,
                patch.object(self.memory, "add", wraps=self.memory.add) as writes,
            ):
                self.adapter.remember(str(expected), locations=["billing.py:2"], expected_snapshot_id=expected)
                budgets.append((refresh.call_count, anchor.call_count, reads.call_count, writes.call_count))
        self.assertEqual(budgets[0], budgets[1])

    def test_freshness_mismatch_rejects_before_anchoring_or_memory_access(self):
        for expectation in ({"expected_commit": "wrong"}, {"expected_snapshot_id": "wrong"}):
            with self.subTest(expectation=expectation), patch.object(self.enola, "anchor") as anchor:
                with patch.object(self.memory, "get_all", side_effect=AssertionError("Unexpected memory scan")):
                    with self.assertRaisesRegex(IntegrationError, "Expected"):
                        self.adapter.remember("Note", locations=["billing.py:2"], **expectation)
                anchor.assert_not_called()
        self.assertEqual(self.memory.add_count, 0)

    def test_commit_expectation_requires_clean_snapshot(self):
        self.enola.receipt["git"]["dirty"] = True
        with self.assertRaisesRegex(IntegrationError, "clean commit"):
            self.adapter.remember("Note", locations=["billing.py:2"], expected_commit="abc")
        saved = self.adapter.remember("Note", locations=["billing.py:2"], expected_snapshot_id="snapshot-1")
        self.assertTrue(saved["id"])

    def test_symbol_name_save_and_explicit_ambiguity_selection(self):
        saved = self.adapter.remember("Note", symbols=["billing.retry"], expected_commit="abc")
        self.assertTrue(saved["id"])
        other = copy.deepcopy(self.enola.anchors[0])
        other["stamp"]["id"], other["file"] = "other", "other.py"
        self.enola.anchors.append(other)
        with self.assertRaisesRegex(IntegrationError, "choose one declaration"):
            self.adapter.remember("Ambiguous", symbols=["retry"])
        selected = self.adapter.remember("Selected", symbols=["retry"], symbol_ids=["other"])
        item = self.memory.get(selected["id"])
        self.assertEqual(json.loads(item["metadata"]["enola_anchors"])[0]["stamp"]["id"], "other")

    def test_shared_id_declarations_require_a_location(self):
        self.enola.anchors.append(copy.deepcopy(self.enola.anchors[0]))
        with self.assertRaisesRegex(IntegrationError, "use --at"):
            self.adapter.remember("Ambiguous", symbols=["retry"], symbol_ids=[STAMP["id"]])

    def test_sync_applies_external_anchor_updates_and_deletes_without_scanning(self):
        saved = self.save()
        item = self.memory.items[0]
        anchors = json.loads(item["metadata"]["enola_anchors"])
        anchors[0]["stamp"]["id"] = "external"
        item["metadata"]["enola_anchors"] = json.dumps(anchors)
        self.enola.nodes = [{"id": "external", "name": "external", "depth": 0}]
        with patch.object(self.memory, "get_all", side_effect=AssertionError("Unexpected scan")):
            self.assertEqual(self.adapter.sync([saved["id"]])["updated"], [saved["id"]])
            self.assertEqual(self.adapter.recall_code(["billing.py:2"])["results"][0]["id"], saved["id"])
            self.memory.items.clear()
            self.assertEqual(self.adapter.sync([saved["id"]])["removed"], [saved["id"]])
            self.assertEqual(self.adapter.recall_code(["billing.py:2"])["missing_memories"], [])
        self.assertEqual(self.adapter.index_status()["indexed_memories"], 0)

    def test_sync_is_atomic_and_does_not_mix_scopes(self):
        first = self.save()
        second = self.save(text="Another note")
        self.memory.items[0]["user_id"] = "other-user"
        original = self.memory.get

        def fail_second(memory_id):
            if memory_id == second["id"]:
                raise TimeoutError("Remote failure")
            return original(memory_id)

        with patch.object(self.memory, "get", side_effect=fail_second):
            with self.assertRaises(TimeoutError):
                self.adapter.sync([first["id"], second["id"]])
        self.assertEqual(self.adapter.index_status()["indexed_memories"], 2)
        self.adapter.sync([first["id"]])
        self.assertEqual(self.adapter.index_status()["indexed_memories"], 1)

    def test_metadata_only_rejects_embedding_operations_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = FakeMemory()
            adapter = CodeMemory(
                memory,
                None,
                user_id="alice",
                repo_key="payments",
                ledger=Path(directory) / "writes.sqlite",
                metadata_only=True,
            )
            with self.assertRaisesRegex(IntegrationError, "metadata-only"):
                adapter.remember("A note", locations=["billing.py:2"])
            with self.assertRaisesRegex(IntegrationError, "metadata-only"):
                adapter.recall("A note")
            self.assertEqual(memory.add_count, 0)
            self.assertEqual(adapter.index_status()["pending_writes"], 0)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.memory, self.enola = FakeMemory(), FakeEnola()
        self.adapter = self.make_adapter()

    def make_adapter(self, user="alice", repo="github.com/acme/payments"):
        return CodeMemory(
            self.memory, self.enola, user_id=user, repo_key=repo, ledger=Path(self.temp.name) / "writes.sqlite"
        )

    def save(self, adapter=None, text="Retries are bounded."):
        return (adapter or self.adapter).remember(text, locations=["billing.py:2"])

    def test_exact_text_and_metadata_round_trip(self):
        text = " Keep two retries.\nPreserve this wording. "
        saved = self.save(text=text)
        self.assertFalse(saved["deduplicated"])
        self.assertEqual(self.memory.items[0]["memory"], text)
        metadata = self.memory.items[0]["metadata"]
        self.assertEqual(json.loads(metadata["enola_anchors"])[0]["stamp"], STAMP)
        self.assertEqual(self.adapter.recall("retries")["results"][0]["checks"][0]["status"], "current")

    def test_duplicate_survives_line_shifts_and_unrelated_snapshot_changes(self):
        first = self.save()
        self.enola.anchors[0]["at"] = "billing.py:20"
        self.enola.receipt["snapshot_id"] = "unrelated-change"
        second = self.save()
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(second["deduplicated"])
        self.assertEqual(self.memory.add_count, 1)

    def test_same_text_on_changed_code_is_a_new_version(self):
        self.save()
        self.enola.anchors[0]["stamp"]["body_hash"] = "sha256:new"
        self.assertFalse(self.save()["deduplicated"])
        self.assertEqual(self.memory.add_count, 2)

    def test_reconcile_lost_response_without_retransmitting(self):
        self.memory.fail_after_write = True
        with self.assertRaises(TimeoutError):
            self.save()
        self.assertTrue(self.save()["deduplicated"])
        self.assertEqual(self.memory.add_count, 1)

    def test_uncertain_missing_write_is_not_retried(self):
        self.memory.fail_before_write = True
        with self.assertRaises(TimeoutError):
            self.save()
        self.memory.fail_before_write = False
        with self.assertRaisesRegex(IntegrationError, "uncertain"):
            self.save()
        self.assertEqual(self.memory.add_count, 1)

    def test_rejects_metadata_loss_and_cross_scope_results(self):
        self.memory.drop_metadata = True
        with self.assertRaisesRegex(IntegrationError, "round-trip"):
            self.save()
        self.memory.drop_metadata = False
        self.memory.items[0]["user_id"] = "mallory"
        self.memory.search = lambda *args, **kwargs: {"results": self.memory.items}
        with self.assertRaisesRegex(IntegrationError, "outside"):
            self.adapter.recall("retries")

    def test_user_and_repository_scopes_do_not_mix(self):
        self.save()
        self.save(self.make_adapter(user="bob"))
        self.save(self.make_adapter(repo="github.com/other/payments"))
        result = self.adapter.validate()
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(self.memory.add_count, 3)

    def test_checks_are_batched_and_never_mutate_memories(self):
        self.save(text="First note")
        self.save(text="Second note")
        original = copy.deepcopy(self.memory.items)
        for status in ("current", "rewritten", "moved", "present", "gone", "ambiguous"):
            self.enola.status = status
            result = self.adapter.validate()
            self.assertEqual(len(self.enola.calls[-1]), 2)
            self.assertEqual(result["results"][0]["needs_review"], status not in {"current", "moved"})
        self.assertEqual(original, self.memory.items)

    def test_bad_anchor_metadata_is_unverified_not_current(self):
        self.save()
        self.memory.items[0]["metadata"]["enola_anchors"] = "not JSON"
        result = self.adapter.validate()["results"][0]
        self.assertTrue(result["needs_review"])
        self.assertIn("anchor_error", result)

    def test_bounded_validation_reports_truncation(self):
        for index in range(3):
            self.save(text=f"Note {index}")
        result = self.adapter.validate(limit=2)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["results"]), 2)

    def test_code_recall_ranks_by_graph_distance_without_semantic_search(self):
        self.enola.anchors[0]["stamp"]["id"] = "nearby"
        self.save(text="A note about the caller")
        self.enola.anchors[0]["stamp"]["id"] = STAMP["id"]
        self.save(text="A note about the target")
        self.enola.anchors[0]["stamp"]["id"] = "unrelated"
        self.save(text="Unrelated note")
        self.enola.nodes.append({"id": "nearby", "name": "checkout.pay", "depth": 1})
        self.memory.search = lambda *args, **kwargs: self.fail("Graph recall must not invoke semantic search")
        recalled = self.adapter.recall_code(["billing.py:2"])
        self.assertEqual(
            [item["memory"] for item in recalled["results"]], ["A note about the target", "A note about the caller"]
        )
        self.assertEqual([item["graph_distance"] for item in recalled["results"]], [0, 1])
        self.assertEqual(recalled["memory_scan"]["checked"], 2)

    def test_code_recall_exposes_limits_and_retains_rewrite_warnings(self):
        self.save(text="First")
        self.save(text="Second")
        self.enola.status = "rewritten"
        recalled = self.adapter.recall_code(["billing.py:2"], limit=1)
        self.assertTrue(recalled["memory_scan"]["truncated"])
        self.assertTrue(recalled["results"][0]["needs_review"])

    def test_code_recall_resolves_a_moved_stamp_to_its_new_node(self):
        self.save()
        self.enola.nodes = [
            {
                "id": "moved",
                "name": "billing.retry",
                "depth": 1,
                "repo": "payments",
                "body_hashes": [STAMP["body_hash"]],
            }
        ]
        self.enola.locate = lambda *, stamps: {
            "stamps": [{"stamp": stamp, "status": "moved", "symbol": {"id": "moved"}} for stamp in stamps]
        }
        recalled = self.adapter.recall_code(["billing.py:2"])
        self.assertEqual(recalled["results"][0]["graph_matches"][0]["node_id"], "moved")
        self.assertFalse(recalled["results"][0]["needs_review"])

    def test_graph_recall_uses_index_and_get_by_id_instead_of_store_scan(self):
        self.save()
        self.memory.get_all = lambda **kwargs: self.fail("Indexed graph recall must not scan Mem0")
        recalled = self.adapter.recall_code(["billing.py:2"])
        self.assertEqual(len(recalled["results"]), 1)
        self.assertTrue(recalled["memory_scan"]["indexed"])

    def test_graph_recall_has_scoped_keyset_pagination(self):
        for index in range(5):
            self.save(text=f"Note {index}")
        seen, cursor = [], None
        while True:
            page = self.adapter.recall_code(["billing.py:2"], limit=2, cursor=cursor)
            seen.extend(item["id"] for item in page["results"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)
        first = self.adapter.recall_code(["billing.py:2"], limit=2)
        self.save(text="New note changes the index")
        with self.assertRaisesRegex(IntegrationError, "cursor"):
            self.adapter.recall_code(["billing.py:2"], limit=2, cursor=first["next_cursor"])

    def test_existing_store_requires_complete_reindex_and_refuses_partial_replacement(self):
        for index in range(3):
            self.save(text=f"Note {index}")
        other = CodeMemory(
            self.memory,
            self.enola,
            user_id="alice",
            repo_key="github.com/acme/payments",
            ledger=Path(self.temp.name) / "new-ledger.sqlite",
        )
        with self.assertRaisesRegex(IntegrationError, "incomplete"):
            other.recall_code(["billing.py:2"])
        with self.assertRaisesRegex(IntegrationError, "limit exceeded"):
            other.reindex(limit=2)
        self.assertEqual(other.index_status()["indexed_memories"], 0)
        self.assertTrue(other.reindex(limit=3)["complete"])
        self.assertEqual(len(other.recall_code(["billing.py:2"])["results"]), 3)

    def test_pending_reconciliation_never_transmits(self):
        self.memory.fail_before_write = True
        with self.assertRaises(TimeoutError):
            self.save()
        key = self.adapter.index_status()["pending_keys"][0]
        self.assertEqual(self.adapter.reconcile(key)["state"], "uncertain")
        with self.assertRaisesRegex(IntegrationError, "uncertain"):
            self.adapter.recall_code(["billing.py:2"])
        self.assertEqual(self.adapter.reconcile(key, confirm_absent=True)["state"], "cleared_after_confirmation")
        self.assertEqual(self.memory.add_count, 1)
        self.assertEqual(self.adapter.index_status()["pending_writes"], 0)

    def test_legacy_ledger_migration_preserves_uncertain_writes(self):
        ledger = Path(self.temp.name) / "legacy.sqlite"
        with sqlite3.connect(ledger) as connection:
            connection.execute("CREATE TABLE writes (key TEXT PRIMARY KEY, state TEXT NOT NULL, memory_id TEXT)")
            connection.execute("INSERT INTO writes VALUES ('legacy-key', 'pending', NULL)")
        upgraded = CodeMemory(
            self.memory, self.enola, user_id="alice", repo_key="github.com/acme/payments", ledger=ledger
        )
        self.assertEqual(upgraded.index_status()["pending_keys"], ["legacy-key"])
        self.assertEqual(upgraded.reconcile("legacy-key")["state"], "uncertain")
        self.assertEqual(upgraded.reconcile("legacy-key", confirm_absent=True)["state"], "cleared_after_confirmation")

    def test_index_preserves_unverified_anchors_in_status(self):
        self.save()
        self.memory.items[0]["metadata"]["enola_anchors"] = "broken JSON"
        state = self.adapter.reindex()
        self.assertTrue(state["complete"])
        self.assertEqual(len(state["unverified_memories"]), 1)
        result = self.adapter.recall_code(["billing.py:2"])
        self.assertEqual(result["results"], [])
        self.assertEqual(len(result["unverified_memories"]), 1)


if __name__ == "__main__":
    unittest.main()
