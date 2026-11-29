import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mem0.integrations.enola.adapter import Enola, IntegrationError


class EnolaContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        # /bin/true is only a discoverable placeholder; every process call is mocked.
        self.enola = Enola(self.repo, "/bin/true")
        self.output = self.repo / ".enola"
        self.output.mkdir()
        self.facts = b'{"id":"a","kind":"symbol"}\n'
        self.insights = b"[]"
        (self.output / "facts.jsonl").write_bytes(self.facts)
        (self.output / "insights.json").write_bytes(self.insights)
        self.receipt = {
            "format_version": 1,
            "snapshot_id": "sha256:snapshot",
            "repo_path": str(self.repo),
            "fact_count": 1,
            "insight_count": 0,
            "output_hashes": {
                "facts.jsonl": "sha256:" + hashlib.sha256(self.facts).hexdigest(),
                "insights.json": "sha256:" + hashlib.sha256(self.insights).hexdigest(),
            },
        }
        self.write_receipt()

    def write_receipt(self):
        (self.output / "receipt.json").write_text(json.dumps(self.receipt), encoding="utf-8")

    def process(self, code=0, stderr=None):
        return subprocess.CompletedProcess([], code, "", stderr if stderr is not None else f"  Output: {self.output}\n")

    @patch("mem0.integrations.enola.adapter.subprocess.run")
    def test_receipt_integrity_and_subprocess_contract(self, run):
        run.return_value = self.process()
        self.assertEqual(self.enola.refresh()["snapshot_id"], "sha256:snapshot")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["cwd"], self.repo)
        self.assertEqual(kwargs["env"]["ENOLA_NO_PROMPTS"], "1")
        self.assertEqual(kwargs["env"]["ENOLA_NO_UPDATE_CHECK"], "1")
        self.assertNotIn("shell", kwargs)
        (self.output / "facts.jsonl").write_bytes(b'{"id":"changed","kind":"symbol"}\n')
        with self.assertRaisesRegex(IntegrationError, "receipt"):
            self.enola.refresh()

    @patch("mem0.integrations.enola.adapter.subprocess.run")
    def test_failed_generation_never_reads_previous_files(self, run):
        run.return_value = self.process(1, "generation failed")
        with self.assertRaisesRegex(IntegrationError, "exited 1"):
            self.enola.refresh()
        run.return_value = self.process(0, "Snapshot unchanged but no path")
        with self.assertRaisesRegex(IntegrationError, "no old snapshot"):
            self.enola.refresh()

    @patch("mem0.integrations.enola.adapter.subprocess.run")
    def test_bad_format_and_counts_are_rejected(self, run):
        run.return_value = self.process()
        self.receipt["format_version"] = 99
        self.write_receipt()
        with self.assertRaisesRegex(IntegrationError, "Unsupported"):
            self.enola.refresh()
        self.receipt["format_version"] = 1
        self.receipt["fact_count"] = 2
        self.write_receipt()
        with self.assertRaisesRegex(IntegrationError, "count"):
            self.enola.refresh()

    @patch.dict(os.environ, {"ENOLA_PATH": "/definitely/missing/enola"})
    def test_broken_explicit_override_never_falls_back(self):
        with self.assertRaisesRegex(IntegrationError, "not found"):
            Enola(self.repo)


if __name__ == "__main__":
    unittest.main()
