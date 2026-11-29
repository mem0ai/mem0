"""Real Enola and Mem0/Qdrant; a local embedding endpoint keeps tests offline."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola.adapter import CodeMemory, Enola, IntegrationError


class Embeddings(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.calls.append(self.path)
        if self.path != "/v1/embeddings":
            self.send_error(500, "An inference request is a test failure")
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        texts = request["input"]
        if isinstance(texts, str):
            texts = [texts]
        vectors = []
        for index, text in enumerate(texts):
            vector = [0.0] * 16
            for word in re.findall(r"\w+", text.lower()):
                vector[hashlib.sha256(word.encode()).digest()[0] % 16] += 1
            norm = math.sqrt(sum(value * value for value in vector)) or 1
            vectors.append({"object": "embedding", "index": index, "embedding": [value / norm for value in vector]})
        body = json.dumps(
            {
                "object": "list",
                "model": request["model"],
                "data": vectors,
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(os.environ.get("ENOLA_INTEGRATION_TESTS") == "1", "run the Docker test target")
class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Embeddings)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        from mem0 import Memory

        # The full SDK suite needs its default telemetry behavior. These real
        # local-store fixtures and their child CLIs must remain isolated from
        # the SDK's shared migration store and external telemetry.
        for fixture_patch in (
            patch.dict(os.environ, {"MEM0_TELEMETRY": "false"}),
            patch("mem0.memory.main.MEM0_TELEMETRY", False),
            patch("mem0.memory.telemetry.MEM0_TELEMETRY", False),
        ):
            fixture_patch.start()
            self.addCleanup(fixture_patch.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="enola-mem0 ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "payments"
        self.repo.mkdir()
        self.git("init")
        self.git("config", "user.name", "Integration test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("remote", "add", "origin", "https://github.com/acme/payments.git")
        self.source = self.repo / "billing.py"
        self.source.write_text("def retry():\n    return 2\n", encoding="utf-8")
        self.git("add", "billing.py")
        self.git("commit", "-m", "Initial code")
        base = f"http://127.0.0.1:{self.server.server_port}/v1"
        self.config = {
            "embedder": {
                "provider": "openai",
                "config": {"api_key": "offline-test", "openai_base_url": base, "embedding_dims": 16},
            },
            "llm": {"provider": "openai", "config": {"api_key": "offline-test", "openai_base_url": base}},
            "vector_store": {
                "provider": "qdrant",
                "config": {
                    "collection_name": "enola_memories",
                    "path": str(self.root / "qdrant"),
                    "embedding_model_dims": 16,
                    "on_disk": True,
                },
            },
            "history_db_path": str(self.root / "history.sqlite"),
        }
        self.memory = Memory.from_config(self.config)
        # Close local Qdrant before deleting its directory or reopening it in CLI tests.
        self.addCleanup(self.memory.vector_store.client.close)
        self.enola = Enola(self.repo)
        self.cli_backend_args = ["--backend", "cli"]
        self.adapter = CodeMemory(
            self.memory,
            self.enola,
            user_id="alice",
            repo_key="github.com/acme/payments",
            ledger=self.root / "writes.sqlite",
        )

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True, stderr=subprocess.STDOUT)

    def save(self):
        return self.adapter.remember("Retry returns two attempts.", locations=["billing.py:1"])

    def status(self):
        return self.adapter.validate()["results"][0]["checks"][0]["status"]

    def test_real_metadata_and_semantic_recall_without_inference(self):
        first = self.save()
        self.assertTrue(self.save()["deduplicated"])
        result = self.adapter.recall("retry attempts")
        self.assertEqual(result["results"][0]["id"], first["id"])
        self.assertEqual(result["results"][0]["checks"][0]["status"], "current")
        stored = self.memory.get_all(filters=self.adapter.filters(), top_k=10)["results"]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["memory"], "Retry returns two attempts.")
        self.assertIn("body_hash", json.loads(stored[0]["metadata"]["enola_anchors"])[0]["stamp"])
        self.assertTrue(Embeddings.calls)
        self.assertEqual(set(Embeddings.calls), {"/v1/embeddings"})

    def test_code_rewrite_move_and_delete(self):
        self.save()
        self.assertEqual(self.status(), "current")
        self.source.write_text("def retry():\n    return 3\n", encoding="utf-8")
        self.assertEqual(self.status(), "rewritten")
        self.source.write_text("def retry():\n    return 2\n", encoding="utf-8")
        self.source.rename(self.repo / "moved.py")
        self.assertEqual(self.status(), "moved")
        (self.repo / "moved.py").unlink()
        # Keep a code file so this is a valid repository with an empty old symbol set.
        (self.repo / "unrelated.py").write_text("def unrelated():\n    return 1\n", encoding="utf-8")
        self.assertEqual(self.status(), "gone")
        stored = self.memory.get_all(filters=self.adapter.filters(), top_k=10)["results"]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["memory"], "Retry returns two attempts.")

    def test_scope_and_exact_location_failures(self):
        self.save()
        other = CodeMemory(
            self.memory,
            self.enola,
            user_id="bob",
            repo_key="github.com/acme/payments",
            ledger=self.root / "other.sqlite",
        )
        self.assertEqual(other.validate()["results"], [])
        with self.assertRaises(IntegrationError):
            self.adapter.remember("No symbol here", locations=["missing.py:1"])

    def test_symbol_name_and_expected_snapshot_use_real_enola(self):
        receipt = self.enola.refresh()
        symbol = self.enola.anchor(["billing.py:1"])[0]["stamp"]
        saved = self.adapter.remember(
            "Named note", symbols=[symbol["name"]], expected_snapshot_id=receipt["snapshot_id"]
        )
        self.assertEqual(saved["snapshot_id"], receipt["snapshot_id"])
        with self.assertRaisesRegex(IntegrationError, "Expected snapshot"):
            self.adapter.remember("Stale note", symbols=[symbol["name"]], expected_snapshot_id="not-served")
        self.assertEqual(len(self.memory.get_all(filters=self.adapter.filters(), top_k=10)["results"]), 1)

    def test_external_delete_sync_uses_real_mem0_without_embeddings(self):
        saved = self.save()
        self.memory.delete(saved["id"])
        before = len(Embeddings.calls)
        self.assertEqual(self.adapter.sync([saved["id"]])["removed"], [saved["id"]])
        self.assertEqual(self.adapter.recall_code(["billing.py:1"])["results"], [])
        self.assertEqual(len(Embeddings.calls), before)

    def test_graph_and_code_recall_use_real_call_edges_without_embeddings(self):
        self.source.write_text("from limits import allowed\n\ndef retry():\n    return allowed()\n", encoding="utf-8")
        (self.repo / "limits.py").write_text("def allowed():\n    return 2\n", encoding="utf-8")
        (self.repo / "checkout.py").write_text(
            "from billing import retry\n\ndef pay():\n    return retry()\n", encoding="utf-8"
        )
        self.adapter.remember("Caller note", locations=["checkout.py:3"])
        self.adapter.remember("Callee note", locations=["limits.py:1"])
        self.adapter.remember("Direct note", locations=["billing.py:3"])
        embeddings_before = len(Embeddings.calls)
        recalled = self.adapter.recall_code(["billing.py:3"], max_depth=1)
        self.assertEqual(len(Embeddings.calls), embeddings_before)

        self.assertEqual(recalled["results"][0]["memory"], "Direct note")
        self.assertEqual(
            {item["memory"] for item in recalled["results"]}, {"Direct note", "Caller note", "Callee note"}
        )
        self.assertEqual(
            {node["name"].split(".")[-1] for node in recalled["graph"]["nodes"]}, {"retry", "pay", "allowed"}
        )
        self.assertFalse(recalled["memory_scan"]["truncated"])

        # Standalone graph inspection never constructs Mem0, so no configuration
        # file, user identity or API key is required.
        env = dict(os.environ)
        env.pop("OPENAI_API_KEY", None)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "mem0.integrations.enola",
                *self.cli_backend_args,
                "--repo",
                str(self.repo),
                "graph",
                "--at",
                "billing.py:3",
                "--max-depth",
                "1",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["nodes"]), 3)
        self.assertEqual(len(Embeddings.calls), embeddings_before)

    def test_code_recall_finds_a_memory_after_a_file_move(self):
        self.save()
        self.source.rename(self.repo / "moved.py")
        recalled = self.adapter.recall_code(["moved.py:1"])
        self.assertEqual(len(recalled["results"]), 1)
        self.assertEqual(recalled["results"][0]["checks"][0]["status"], "moved")
        self.assertFalse(recalled["results"][0]["needs_review"])

    def test_cli_outputs_one_json_document(self):
        self.save()
        self.memory.vector_store.client.close()
        config = self.root / "config.json"
        config.write_text(json.dumps(self.config), encoding="utf-8")
        command = [
            sys.executable,
            "-m",
            "mem0.integrations.enola",
            *self.cli_backend_args,
            "--repo",
            str(self.repo),
            "--repo-key",
            "github.com/acme/payments",
            "--user-id",
            "alice",
            "--config",
            str(config),
            "--state-dir",
            str(self.root),
            "validate",
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["results"][0]["checks"][0]["status"], "current")
        embeddings_before = len(Embeddings.calls)
        result = subprocess.run(command[:-1] + ["recall-code", "--at", "billing.py:1"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["results"][0]["graph_distance"], 0)
        self.assertEqual(len(Embeddings.calls), embeddings_before)


if __name__ == "__main__":
    unittest.main()
