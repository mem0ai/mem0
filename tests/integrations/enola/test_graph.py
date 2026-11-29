import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola.adapter import Enola, IntegrationError, main


def fact(identity, name, file, relations=(), line=1):
    return {
        "id": identity,
        "repo": "payments",
        "kind": "symbol",
        "name": name,
        "file": file,
        "line": line,
        "end_line": line + 2,
        "relations": list(relations),
    }


def call(identity, name="ignored readable spelling"):
    return {"kind": "calls", "target": name, "target_id": identity}


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.enola = Enola(self.repo, "/bin/true")
        self.enola.directory = self.repo / ".enola"
        self.enola.directory.mkdir()
        self.facts = [
            fact("seed", "billing.retry", "billing.py", [call("callee")]),
            fact("caller", "checkout.pay", "checkout.py", [call("seed")]),
            fact("callee", "limits.allowed", "limits.py", [call("deep")]),
            fact("deep", "storage.lookup", "storage.py", [call("seed")]),
            # A readable target matching a real symbol is still unresolved when
            # Enola omitted target_id. The adapter must not invent an edge.
            fact(
                "seed",
                "billing.retry",
                "billing.py",
                [
                    {"kind": "calls", "target": "unrelated.retry"},
                    {"kind": "calls", "target_id": "absent", "target": "external.call"},
                ],
                line=20,
            ),
            fact("unrelated", "unrelated.retry", "other.py"),
            fact("type", "types.Policy", "types.py"),
        ]
        self.write_snapshot()
        self.anchors = [
            {
                "at": "billing.py:1",
                "file": "billing.py",
                "stamp": {"id": "seed", "repo": "payments", "name": "billing.retry", "body_hash": "hash"},
            }
        ]
        anchor = patch.object(self.enola, "anchor", return_value=self.anchors)
        anchor.start()
        self.addCleanup(anchor.stop)

    def write_snapshot(self):
        output = self.enola.directory
        artifacts = {
            "facts.jsonl": "".join(json.dumps(fact) + "\n" for fact in self.facts).encode(),
            "insights.json": b"[]",
        }
        for name, data in artifacts.items():
            (output / name).write_bytes(data)
        self.enola.receipt = {
            "snapshot_id": "sha256:graph",
            "format_version": 1,
            "repo_path": str(self.repo),
            "fact_count": len(self.facts),
            "insight_count": 0,
            "output_hashes": {name: "sha256:" + hashlib.sha256(data).hexdigest() for name, data in artifacts.items()},
        }
        (output / "receipt.json").write_text(json.dumps(self.enola.receipt), encoding="utf-8")

    def graph(self, **kwargs):
        return self.enola.neighborhood(["billing.py:1"], **kwargs)

    def test_callers_callees_and_direction_are_distinct(self):
        outgoing = self.graph(direction="outgoing", max_depth=1)
        self.assertEqual({n["id"] for n in outgoing["nodes"]}, {"seed", "callee"})
        incoming = self.graph(direction="incoming", max_depth=1)
        self.assertEqual({n["id"] for n in incoming["nodes"]}, {"seed", "caller", "deep"})
        self.assertTrue(all(n["via"]["direction"] == "incoming" for n in incoming["nodes"] if n["depth"]))

    def test_two_hops_and_cycles_preserve_shortest_distance(self):
        graph = self.graph(direction="outgoing", max_depth=2)
        self.assertEqual({n["id"]: n["depth"] for n in graph["nodes"]}, {"seed": 0, "callee": 1, "deep": 2})
        self.assertEqual(len(graph["edges"]), 3)
        self.assertFalse(graph["stats"]["truncated"])
        self.assertTrue(self.graph(direction="outgoing", max_depth=1)["stats"]["depth_limited"])

    def test_duplicate_records_union_locations_and_report_unresolved_edges(self):
        graph = self.graph()
        seed = next(n for n in graph["nodes"] if n["id"] == "seed")
        self.assertEqual(len(seed["locations"]), 2)
        self.assertNotIn("unrelated", {n["id"] for n in graph["nodes"]})
        self.assertEqual(
            {e["reason"] for e in graph["unresolved_edges"]},
            {"no_resolved_target_id", "target_id_missing_from_snapshot"},
        )
        self.assertEqual(graph["stats"]["snapshot_unresolved_edges"], 2)

    def test_cap_is_explicit_and_seed_is_retained(self):
        graph = self.graph(max_nodes=1)
        self.assertTrue(graph["stats"]["truncated"])
        self.assertEqual([n["id"] for n in graph["nodes"]], ["seed"])
        self.assertEqual(graph["edges"], [])

    def test_relation_filters_do_not_mix_calls_and_type_usage(self):
        self.facts[0]["relations"].append({"kind": "uses", "target": "types.Policy", "target_id": "type"})
        self.write_snapshot()
        graph = self.graph(relations=("uses",))
        self.assertEqual({n["id"] for n in graph["nodes"]}, {"seed", "type"})
        self.assertEqual({e["kind"] for e in graph["edges"]}, {"uses"})

    def test_historical_facts_without_ids_are_counted_as_omitted(self):
        self.facts.append({"repo": "payments", "kind": "symbol", "name": "legacy", "file": "legacy.py"})
        self.write_snapshot()
        self.assertEqual(self.graph()["stats"]["snapshot_facts_without_ids"], 1)

    def test_invalid_bounds_and_snapshot_drift_are_errors(self):
        for options in ({"max_depth": 0}, {"max_nodes": 0}, {"direction": "guess"}, {"relations": ()}):
            with self.subTest(options=options), self.assertRaises(IntegrationError):
                self.graph(**options)
        receipt = json.loads((self.enola.directory / "receipt.json").read_text())
        receipt["snapshot_id"] = "sha256:new"
        (self.enola.directory / "receipt.json").write_text(json.dumps(receipt))
        with self.assertRaisesRegex(IntegrationError, "changed"):
            self.graph()

    def test_graph_cli_needs_no_memory_configuration_or_instance(self):
        with (
            patch("mem0.integrations.enola.adapter.Enola", return_value=self.enola),
            patch("mem0.Memory", side_effect=AssertionError("Graph must not construct Memory")),
        ):
            with patch.object(self.enola, "refresh"), contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(
                    main(["--backend", "cli", "--repo", str(self.repo), "graph", "--at", "billing.py:1"]), 0
                )
        self.assertEqual(json.loads(stdout.getvalue())["seeds"], self.anchors)


if __name__ == "__main__":
    unittest.main()
