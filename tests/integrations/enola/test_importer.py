import copy
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mem0.integrations.enola import (
    EnolaImporter,
    IntegrationError,
    generate_snapshot,
    read_snapshot,
)


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fact = {
            "id": "a" * 32,
            "repo": "api",
            "kind": "symbol",
            "name": "billing.retry",
            "file": "billing.py",
            "line": 1,
            "props": {"body_hash": "old"},
            "relations": [{"kind": "calls", "target": "limits.allowed", "target_id": "b" * 32}],
        }
        self.other = {
            **copy.deepcopy(self.fact),
            "id": "b" * 32,
            "repo": "limits",
            "name": "limits.allowed",
            "relations": [],
        }
        self.finding = {
            "source": "cycles",
            "title": "Cycle",
            "description": "Review this cycle",
            "evidence": [{"fact": "billing.retry", "fact_id": "a" * 32}],
        }
        self.flow = {
            "id": "c" * 32,
            "repo": "api",
            "name": "retry flow",
            "entry": {"id": "a" * 32},
            "summary": "Retry calls limits.allowed",
        }
        self.write_snapshot()
        self.items = {}
        self.memory = Mock()
        self.memory.get_all.side_effect = self.get_all
        self.memory.add.side_effect = self.add
        self.memory.update.side_effect = self.update
        self.memory.delete.side_effect = lambda memory_id: self.items.pop(memory_id)
        self.importer = EnolaImporter(self.memory, user_id="alice", repo_key="github.com/acme/cluster")

    def write_snapshot(self, facts=None, insights=None, flows=None, snapshot_id="snapshot-1"):
        facts = [self.fact, self.other] if facts is None else facts
        insights = [self.finding] if insights is None else insights
        flows = [self.flow] if flows is None else flows
        artifacts = {
            "facts.jsonl": "".join(json.dumps(fact) + "\n" for fact in facts).encode(),
            "insights.json": json.dumps(insights).encode(),
            "flows.json": json.dumps({"flows": flows}).encode(),
        }
        self.receipt = {
            "format_version": 1,
            "snapshot_id": snapshot_id,
            "fact_count": len(facts),
            "insight_count": len(insights),
            "members": [{"repo": "api"}, {"repo": "limits"}],
            "quality": {"parse_errors": 2},
            "output_hashes": {name: "sha256:" + hashlib.sha256(data).hexdigest() for name, data in artifacts.items()},
        }
        for name, data in artifacts.items():
            (self.root / name).write_bytes(data)
        self.write_receipt()

    def write_receipt(self):
        (self.root / "receipt.json").write_text(json.dumps(self.receipt))

    def get_all(self, *, filters, top_k):
        matches = [
            item
            for item in self.items.values()
            if all(({**item["metadata"], "user_id": item["user_id"]}).get(k) == v for k, v in filters.items())
        ]
        return {"results": copy.deepcopy(matches[:top_k])}

    def add(self, text, *, user_id, metadata, infer):
        self.assertFalse(infer)
        memory_id = str(self.memory.add.call_count)
        self.items[memory_id] = {
            "id": memory_id,
            "memory": text,
            "user_id": user_id,
            "metadata": copy.deepcopy(metadata),
        }
        return {"results": [{"id": memory_id}]}

    def update(self, memory_id, *, text, metadata):
        if text is not None:
            self.items[memory_id]["memory"] = text
        self.items[memory_id]["metadata"].update(copy.deepcopy(metadata))

    def test_import_preserves_facts_typed_links_findings_flows_and_provenance(self):
        report = self.importer.import_snapshot(self.root)
        self.assertEqual(report["added"], 5)
        records = {item["metadata"]["enola_id"]: item for item in self.items.values()}
        self.assertEqual(json.loads(records["fact:" + "a" * 32]["metadata"]["enola_data"]), [self.fact])
        provenance = json.loads(records["provenance"]["metadata"]["enola_data"])
        self.assertEqual(provenance, self.receipt)
        self.assertEqual(
            {item["metadata"]["enola_kind"] for item in records.values()},
            {"symbol", "insight", "flow", "provenance"},
        )
        self.assertTrue(all(item["user_id"] == "alice" for item in records.values()))

    def test_reimport_is_idempotent_and_changes_update_the_existing_memory(self):
        self.importer.import_snapshot(self.root)
        self.assertEqual(self.importer.import_snapshot(self.root)["unchanged"], 5)
        memory_id = next(k for k, item in self.items.items() if item["metadata"]["enola_id"] == "fact:" + "a" * 32)
        self.fact["props"]["body_hash"] = "rewritten"
        self.write_snapshot(snapshot_id="snapshot-2")
        report = self.importer.import_snapshot(self.root)
        self.assertEqual(report["added"], 0)
        self.assertEqual(report["updated"], 5)
        self.assertIn("rewritten", self.items[memory_id]["memory"])
        self.assertEqual(sum(call.kwargs["text"] is not None for call in self.memory.update.call_args_list), 1)

    def test_duplicate_fact_ids_keep_all_declarations_and_unresolved_references(self):
        variant = {
            **self.fact,
            "line": 20,
            "props": {"body_hash": "overload"},
            "relations": [{"kind": "calls", "target": "unknown"}],
        }
        self.write_snapshot(facts=[self.fact, variant, self.other])
        self.importer.import_snapshot(self.root)
        record = next(item for item in self.items.values() if item["metadata"]["enola_id"] == "fact:" + "a" * 32)
        variants = json.loads(record["metadata"]["enola_data"])
        self.assertEqual({row["line"] for row in variants}, {1, 20})
        unresolved = next(row for row in variants if row["line"] == 20)["relations"][0]
        self.assertNotIn("target_id", unresolved)

    def test_finding_description_changes_update_the_same_identity(self):
        self.importer.import_snapshot(self.root)
        finding_id = next(key for key, item in self.items.items() if item["metadata"]["enola_kind"] == "insight")
        self.finding["description"] = "Updated explanation of the same cycle"
        self.write_snapshot()
        report = self.importer.import_snapshot(self.root)
        self.assertEqual(report["added"], 0)
        self.assertEqual(report["updated"], 2)  # Finding plus the receipt's new artifact hash.
        self.assertIn("Updated explanation", self.items[finding_id]["memory"])

    def test_prune_is_explicit_and_only_removes_imported_records_in_scope(self):
        self.importer.import_snapshot(self.root)
        foreign = copy.deepcopy(next(iter(self.items.values())))
        foreign["id"], foreign["user_id"] = "foreign", "bob"
        self.items["foreign"] = foreign
        self.write_snapshot(facts=[self.fact], insights=[], flows=[])
        self.assertEqual(self.importer.import_snapshot(self.root)["deleted"], 0)
        self.assertEqual(self.importer.import_snapshot(self.root, prune=True)["deleted"], 3)
        self.assertIn("foreign", self.items)
        self.assertEqual(len(self.items), 3)

    def test_corruption_is_rejected_before_memory_access(self):
        for filename in ("facts.jsonl", "insights.json", "flows.json"):
            self.write_snapshot()
            (self.root / filename).write_bytes(b"broken")
            with self.subTest(filename=filename), self.assertRaisesRegex(IntegrationError, "receipt"):
                self.importer.import_snapshot(self.root, prune=True)
        self.memory.get_all.assert_not_called()
        self.memory.add.assert_not_called()
        self.memory.delete.assert_not_called()

    def test_bad_format_count_and_relation_shape_are_rejected(self):
        for change in ({"format_version": 99}, {"fact_count": 999}):
            self.write_snapshot()
            self.receipt.update(change)
            self.write_receipt()
            with self.assertRaises(IntegrationError):
                self.importer.import_snapshot(self.root)
        self.fact["relations"] = [{"kind": "calls"}]
        self.write_snapshot()
        with self.assertRaisesRegex(IntegrationError, "Relation"):
            self.importer.import_snapshot(self.root)
        self.memory.add.assert_not_called()

    def test_absent_flow_renderer_does_not_import_a_stale_flow_file(self):
        self.receipt["output_hashes"].pop("flows.json")
        self.write_receipt()
        self.assertEqual(read_snapshot(self.root).flows, [])
        self.receipt["renderers"] = ["flows"]
        self.write_receipt()
        with self.assertRaisesRegex(IntegrationError, "declares flows"):
            read_snapshot(self.root)

    def test_limit_and_duplicate_imported_ids_fail_before_mutation(self):
        with self.assertRaisesRegex(IntegrationError, "limit"):
            self.importer.import_snapshot(self.root, limit=1)
        self.memory.add.assert_not_called()
        self.importer.import_snapshot(self.root)
        duplicate = copy.deepcopy(next(iter(self.items.values())))
        duplicate["id"] = "duplicate"
        self.items["duplicate"] = duplicate
        self.memory.add.reset_mock()
        with self.assertRaisesRegex(IntegrationError, "duplicate"):
            self.importer.import_snapshot(self.root, prune=True)
        self.memory.add.assert_not_called()
        self.memory.delete.assert_not_called()

    def test_failed_write_does_not_retry_or_prune(self):
        self.importer.import_snapshot(self.root)
        self.fact["props"] = {"body_hash": "new"}
        self.write_snapshot(facts=[self.fact], insights=[], flows=[])
        self.memory.update.side_effect = TimeoutError("uncertain")
        with self.assertRaises(TimeoutError):
            self.importer.import_snapshot(self.root, prune=True)
        self.assertEqual(self.memory.update.call_count, 1)
        self.memory.delete.assert_not_called()

    @patch("mem0.integrations.enola.adapter.subprocess.run")
    def test_generate_accepts_a_cluster_config_and_uses_reported_output(self, run):
        config = self.root / "cluster.yaml"
        config.write_text('repos: ["/repos/api", "/repos/limits"]\n')
        run.return_value = subprocess.CompletedProcess([], 0, "", f"  Output: {self.root}\n")
        snapshot = generate_snapshot(config, executable="/bin/true")
        self.assertEqual(len(snapshot.facts), 2)
        self.assertEqual(run.call_args.args[0][-1], str(config))
        self.assertEqual(run.call_args.kwargs["cwd"], self.root)
        self.assertEqual(run.call_args.kwargs["env"]["ENOLA_NO_UPDATE_CHECK"], "1")
        self.assertNotIn("shell", run.call_args.kwargs)
        run.return_value = subprocess.CompletedProcess([], 1, "", "failed generation")
        with self.assertRaisesRegex(IntegrationError, "exited"):
            generate_snapshot(config, executable="/bin/true")
        run.return_value = subprocess.CompletedProcess([], 0, "", "no output path")
        with self.assertRaisesRegex(IntegrationError, "no old snapshot"):
            generate_snapshot(config, executable="/bin/true")
