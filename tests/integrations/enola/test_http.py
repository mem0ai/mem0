import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola.adapter import IntegrationError, main
from mem0.integrations.enola.http import HttpEnola


class HttpContractTests(unittest.TestCase):
    def test_compatibility_preflight_checks_fields_and_is_cached(self):
        backend = HttpEnola("/repo", "http://localhost:7341/mcp", "a" * 64)
        fields = {
            "snapshot_receipt": ["output_mode"],
            "locate": ["locations", "names", "stamps"],
            "traverse": ["start", "direction", "relation_kinds", "max_depth", "max_nodes", "output_mode"],
            "query_facts": ["names", "offset", "limit", "output_mode"],
        }
        response = {
            "server": {"name": "enola", "version": "0.5.4"},
            "tools": [
                {"name": name, "inputSchema": {"properties": {field: {} for field in keys}}}
                for name, keys in fields.items()
            ],
        }
        with patch.object(backend, "_call", return_value=response) as call:
            self.assertTrue(backend.check_compatibility()["compatible"])
            self.assertTrue(backend.check_compatibility()["cached"])
            self.assertEqual(call.call_count, 1)
            response["tools"][1]["inputSchema"]["properties"].pop("names")
            with self.assertRaisesRegex(IntegrationError, "locate.names"):
                backend.check_compatibility(force=True)

    def setUp(self):
        self.enola = HttpEnola("/repo", "http://localhost:7341/mcp", "a" * 64)
        self.receipt = {"format_version": 1, "snapshot_id": "sha256:first", "repo_path": "/repo", "quality": {}}
        self.calls = []
        self.symbol = {
            "id": "seed",
            "repo": "payments",
            "name": "billing.retry",
            "file": "billing.py",
            "line": 1,
            "body_hash": "body",
            "symbol_kind": "function",
        }
        self.enola._call = self.call

    def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        if tool == "snapshot_receipt":
            return copy.deepcopy(self.receipt)
        if tool == "locate":
            if "locations" in arguments:
                return {"locations": [{"match": "span", "symbols": [self.symbol]} for _ in arguments["locations"]]}
            if "names" in arguments:
                ids = {"billing.retry": "seed", "checkout.pay": "caller", "limits.allowed": "callee"}
                return {
                    "names": [
                        {
                            "name": name,
                            "match": "one",
                            "symbols": [
                                {
                                    "id": ids[name],
                                    "name": name,
                                    "repo": "payments",
                                    "file": name.split(".")[0] + ".py",
                                }
                            ],
                        }
                        for name in arguments["names"]
                    ]
                }
            return {
                "stamps": [
                    {"i": index, "status": "current", "symbol": self.symbol}
                    for index in reversed(range(len(arguments["stamps"])))
                ]
            }
        if tool == "traverse":
            target = "checkout.pay" if arguments["direction"] == "reverse" else "limits.allowed"
            return {
                "nodes": [
                    {"name": "billing.retry", "depth": 0, "kind": "symbol"},
                    {"name": target, "depth": 1, "kind": "symbol"},
                ],
                "edges": [
                    {
                        "source": target if arguments["direction"] == "reverse" else "billing.retry",
                        "target": "billing.retry" if arguments["direction"] == "reverse" else target,
                        "kind": "calls",
                    }
                ],
                "stats": {"truncated": False},
            }
        if tool == "query_facts":
            return {
                "facts": [
                    {
                        "name": name,
                        "kind": "symbol",
                        "repo": "payments",
                        "file": name.split(".")[0] + ".py",
                        "line": 1,
                        "props": {"body_hash": name},
                    }
                    for name in arguments["names"]
                ],
                "has_more": False,
            }
        self.fail(f"Unexpected tool: {tool}")

    def test_refresh_reads_receipt_and_never_indexes(self):
        self.enola.refresh()
        self.assertEqual([tool for tool, _ in self.calls], ["snapshot_receipt"])

    def test_stamp_positions_are_restored_and_requests_are_batched(self):
        self.enola.refresh()
        stamps = [{**self.symbol, "id": str(index)} for index in range(501)]
        result = self.enola.locate(stamps=stamps)
        self.assertEqual([row["stamp"]["id"] for row in result["stamps"]], [str(index) for index in range(501)])
        batches = [args["stamps"] for tool, args in self.calls if tool == "locate"]
        self.assertEqual([len(batch) for batch in batches], [500, 1])

    def test_snapshot_drift_and_wrong_repository_are_errors(self):
        self.enola.refresh()
        self.receipt["snapshot_id"] = "sha256:new"
        with self.assertRaisesRegex(IntegrationError, "changed"):
            self.enola.locate(locations=["billing.py:1"])
        self.receipt["repo_path"] = "/other"
        with self.assertRaisesRegex(IntegrationError, "requested"):
            self.enola.refresh()

    def test_graph_uses_native_traverse_and_maps_fact_identities(self):
        self.enola.refresh()
        graph = self.enola.neighborhood(["billing.py:1"])
        self.assertEqual({node["id"] for node in graph["nodes"]}, {"seed", "caller", "callee"})
        self.assertEqual({args["direction"] for tool, args in self.calls if tool == "traverse"}, {"forward", "reverse"})
        self.assertTrue(all(edge["precision"] == "graph_name" for edge in graph["edges"]))
        self.assertTrue(all(node["body_hashes"] for node in graph["nodes"]))

    def test_isolated_symbol_with_null_edges_is_retained(self):
        original = self.enola._call

        def isolated(tool, arguments):
            if tool == "traverse":
                return {
                    "nodes": [{"name": "billing.retry", "depth": 0, "kind": "symbol"}],
                    "edges": None,
                    "stats": {"truncated": False},
                }
            return original(tool, arguments)

        self.enola._call = isolated
        self.enola.refresh()
        graph = self.enola.neighborhood(["billing.py:1"])
        self.assertEqual([node["id"] for node in graph["nodes"]], ["seed"])
        self.assertEqual(graph["nodes"][0]["depth"], 0)
        self.assertEqual(graph["edges"], [])
        self.assertFalse(graph["stats"]["truncated"])

    def test_missing_or_malformed_traversal_fields_are_rejected(self):
        original = self.enola._call
        for field in ("nodes", "edges"):
            for invalid in ("missing", False, {}, "invalid"):
                with self.subTest(field=field, invalid=invalid):

                    def malformed(tool, arguments):
                        response = original(tool, arguments)
                        if tool == "traverse":
                            if invalid == "missing":
                                del response[field]
                            else:
                                response[field] = invalid
                        return response

                    self.enola._call = malformed
                    self.enola.refresh()
                    with self.assertRaisesRegex(IntegrationError, "incomplete graph traversal"):
                        self.enola.neighborhood(["billing.py:1"])

    def test_identity_lookup_does_not_use_suffix_matches_or_other_files(self):
        original = self.enola._call

        def extra_symbols(tool, arguments):
            response = original(tool, arguments)
            if tool == "locate" and "names" in arguments:
                for row in response["names"]:
                    symbol = row["symbols"][0]
                    row["symbols"].extend(
                        [
                            {**symbol, "id": "other-file", "file": "other.py"},
                            {**symbol, "id": "suffix-match", "name": "other." + symbol["name"]},
                            {**symbol, "id": "other-repo", "repo": "other"},
                        ]
                    )
            return response

        self.enola._call = extra_symbols
        self.enola.refresh()
        graph = self.enola.neighborhood(["billing.py:1"])
        self.assertEqual({node["id"] for node in graph["nodes"]}, {"seed", "caller", "callee"})

    def test_missing_seed_identity_is_not_guessed(self):
        original = self.enola._call

        def missing_symbol(tool, arguments):
            response = original(tool, arguments)
            if tool == "locate" and "names" in arguments:
                for row in response["names"]:
                    row["symbols"] = []
            return response

        self.enola._call = missing_symbol
        self.enola.refresh()
        with self.assertRaisesRegex(IntegrationError, "seed fact identity"):
            self.enola.neighborhood(["billing.py:1"])

    def test_name_lookups_are_batched(self):
        original = self.enola._call

        def named(tool, arguments):
            if tool == "locate" and "names" in arguments:
                self.calls.append((tool, arguments))
                return {"names": [{"name": name, "match": "none"} for name in arguments["names"]]}
            return original(tool, arguments)

        self.enola._call = named
        self.enola.refresh()
        names = [str(index) for index in range(501)]
        self.assertEqual([row["name"] for row in self.enola.locate(names=names)["names"]], names)
        self.assertEqual([len(args["names"]) for tool, args in self.calls if tool == "locate"], [500, 1])

    def test_fact_pagination_is_complete(self):
        original = self.enola._call

        def paged(tool, args):
            if tool == "query_facts":
                offset = args["offset"]
                return {"facts": [{"id": str(offset)}], "has_more": offset < 2}
            return original(tool, args)

        self.enola._call = paged
        self.assertEqual([fact["id"] for fact in self.enola._facts(["name"])], ["0", "1", "2"])

    def test_http_is_default_and_graph_cli_never_constructs_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            token = Path(directory) / "token"
            token.write_text("a" * 64)
            with (
                patch("mem0.integrations.enola.http.HttpEnola", return_value=self.enola),
                patch("mem0.Memory", side_effect=AssertionError("Graph must not construct Memory")),
            ):
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    code = main(["--repo", "/repo", "--token-file", str(token), "graph", "--at", "billing.py:1"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout.getvalue())["stats"]["backend"], "http")


if __name__ == "__main__":
    unittest.main()
