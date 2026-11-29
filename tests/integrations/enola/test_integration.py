"""Real Enola CLI and Mem0/Qdrant, with only the model provider stubbed."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola import EnolaImporter, generate_snapshot


@unittest.skipUnless(os.environ.get("ENOLA_INTEGRATION_TESTS") == "1", "enable ENOLA_INTEGRATION_TESTS")
class IntegrationTests(unittest.TestCase):
    def setUp(self):
        from mem0 import Memory

        for fixture_patch in (
            patch.dict(os.environ, {"MEM0_TELEMETRY": "false"}),
            patch("mem0.memory.main.MEM0_TELEMETRY", False),
            patch("mem0.memory.telemetry.MEM0_TELEMETRY", False),
        ):
            fixture_patch.start()
            self.addCleanup(fixture_patch.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="mem0 enola ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "api"
        self.repo.mkdir()
        self.source = self.repo / "billing.py"
        self.source.write_text("def retry():\n    return 2\n")
        self.memory = Memory.from_config(
            {
                "embedder": {"provider": "openai", "config": {"api_key": "offline-test", "embedding_dims": 16}},
                "llm": {"provider": "openai", "config": {"api_key": "offline-test"}},
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "path": str(self.root / "qdrant"),
                        "collection_name": "architecture",
                        "embedding_model_dims": 16,
                    },
                },
                "history_db_path": str(self.root / "history.sqlite"),
            }
        )
        self.addCleanup(self.memory.close)
        self.addCleanup(self.memory.vector_store.client.close)
        provider = patch.object(self.memory.embedding_model, "embed", side_effect=self.embed)
        self.embeddings = provider.start()
        self.addCleanup(provider.stop)
        inference = patch.object(
            self.memory.llm, "generate_response", side_effect=AssertionError("Unexpected inference")
        )
        inference.start()
        self.addCleanup(inference.stop)
        self.importer = EnolaImporter(self.memory, user_id="alice", repo_key="acme/api")

    @staticmethod
    def embed(text, *args, **kwargs):
        slot = hashlib.sha256(text.encode()).digest()[0] % 16
        return [float(index == slot) for index in range(16)]

    def test_real_snapshot_import_update_and_semantic_retrieval(self):
        first = self.importer.import_repository(self.repo)
        self.assertGreater(first["added"], 1)
        stored = self.memory.get_all(filters=self.importer.filters(), top_k=1000)["results"]
        symbol = next(item for item in stored if item["metadata"]["enola_kind"] == "symbol")
        self.source.write_text("def retry():\n    return 3\n")
        self.importer.import_repository(self.repo)
        updated = self.memory.get(symbol["id"])
        self.assertNotEqual(updated["memory"], symbol["memory"])
        before = self.embeddings.call_count
        self.importer.import_snapshot(self.repo / ".enola")
        self.assertEqual(self.embeddings.call_count, before)
        result = self.memory.search("retry", filters=self.importer.filters(), top_k=5, threshold=0)
        self.assertTrue(result["results"])
        self.assertTrue(all(item["metadata"]["enola_source"] == "enola-snapshot" for item in result["results"]))
        self.assertEqual(self.memory.get_all(filters={**self.importer.filters(), "user_id": "bob"})["results"], [])

    def test_real_cluster_preserves_repository_labels_and_relationships(self):
        other = self.root / "limits"
        other.mkdir()
        (other / "limits.py").write_text("def allowed():\n    return 2\n")
        config = self.root / "cluster.yaml"
        config.write_text("repos:\n" + "".join(f"  - {json.dumps(str(repo))}\n" for repo in (self.repo, other)))
        snapshot = generate_snapshot(config)
        self.assertEqual({fact["repo"] for fact in snapshot.facts}, {"api", "limits"})
        report = self.importer.import_repository(config)
        self.assertGreater(report["added"], 2)
        stored = self.memory.get_all(filters=self.importer.filters(), top_k=1000)["results"]
        repos = {
            row["repo"]
            for item in stored
            if item["metadata"]["enola_id"].startswith("fact:")
            for row in json.loads(item["metadata"]["enola_data"])
        }
        self.assertEqual(repos, {"api", "limits"})
        imported = [
            row
            for item in stored
            if item["metadata"]["enola_id"].startswith("fact:")
            for row in json.loads(item["metadata"]["enola_data"])
        ]
        expected = {json.dumps(fact, sort_keys=True) for fact in snapshot.facts}
        self.assertEqual({json.dumps(fact, sort_keys=True) for fact in imported}, expected)
