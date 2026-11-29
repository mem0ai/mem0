"""Opt-in real Ollama smoke test; standard Docker tests remain offline."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0 import Memory
from mem0.integrations.enola import CodeMemory, Enola


@unittest.skipUnless(os.environ.get("ENOLA_OLLAMA_TESTS") == "1", "start Compose and enable the live Ollama test")
class OllamaProviderTests(unittest.TestCase):
    def test_real_embeddings_store_search_and_metadata_recall_without_openai_or_llm(self):
        config_path = Path(__file__).resolve().parents[3] / "integrations/enola/mem0-config.json"
        config = json.loads(config_path.read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "payments"
            repo.mkdir()
            (repo / "billing.py").write_text("def retry():\n    return 2\n")
            for command in (
                ["init"],
                ["config", "user.name", "Integration test"],
                ["config", "user.email", "test@example.invalid"],
                ["add", "billing.py"],
                ["commit", "-m", "Initial fixture"],
            ):
                subprocess.run(["git", *command], cwd=repo, check=True, capture_output=True)
            config["vector_store"]["config"]["path"] = str(root / "qdrant")
            config["vector_store"]["config"]["collection_name"] = "ollama_smoke"
            config["history_db_path"] = str(root / "history.sqlite")
            with patch.dict(os.environ, {"OPENAI_API_KEY": "", "OPENROUTER_API_KEY": ""}):
                memory = Memory.from_config(config)
                try:
                    notes = CodeMemory(
                        memory, Enola(repo), user_id="ollama-test", repo_key="payments", ledger=root / "writes.sqlite"
                    )
                    with patch.object(memory.llm, "generate_response", side_effect=AssertionError("No LLM inference")):
                        saved = notes.remember("Retry returns two attempts.", locations=["billing.py:1"])
                        recalled = notes.recall("How many retry attempts are allowed?")
                        self.assertEqual(recalled["results"][0]["id"], saved["id"])
                        with patch.object(memory.embedding_model, "embed", side_effect=AssertionError("No embeddings")):
                            checked = notes.validate()
                            related = notes.recall_code(["billing.py:1"])
                        self.assertEqual(checked["results"][0]["checks"][0]["status"], "current")
                        self.assertEqual(related["results"][0]["id"], saved["id"])
                finally:
                    memory.vector_store.client.close()
