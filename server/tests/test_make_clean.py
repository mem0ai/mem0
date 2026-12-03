"""Exercise the destructive clean target only in a disposable directory."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"


class CleanTargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mem0-clean-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copyfile(MAKEFILE, self.root / "Makefile")
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> docker-calls\n')
        docker.chmod(0o755)
        self.env = os.environ.copy()
        self.env["PATH"] = f'{bin_dir}:{self.env["PATH"]}'

    def run_clean(self, answer="", *args):
        return subprocess.run(
            ["make", "clean", *args],
            cwd=self.root,
            env=self.env,
            input=answer,
            capture_output=True,
            text=True,
        )

    def test_confirmed_clean_removes_host_history_after_docker_volumes(self):
        history = self.root / "history"
        history.mkdir()
        (history / "history.db").write_text("synthetic history")
        (history / "telemetry.json").write_text("synthetic telemetry")

        result = self.run_clean("yes\n")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "docker-calls").read_text().splitlines(), ["compose down -v"])
        self.assertFalse(history.exists())

    def test_clean_requires_confirmation(self):
        history = self.root / "history"
        history.mkdir()
        (history / "history.db").write_text("synthetic history")

        result = self.run_clean("no\n")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((history / "history.db").exists())
        self.assertFalse((self.root / "docker-calls").exists())

    def test_failed_docker_cleanup_preserves_host_history(self):
        history = self.root / "history"
        history.mkdir()
        (history / "history.db").write_text("synthetic history")
        docker = self.root / "bin" / "docker"
        docker.write_text('#!/bin/sh\nexit 1\n')

        result = self.run_clean("", "CLEAN_CONFIRM=1")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((history / "history.db").exists())

    def test_clean_rejects_symlinked_history(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        (self.root / "history").symlink_to(outside, target_is_directory=True)

        result = self.run_clean("", "CLEAN_CONFIRM=1")

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((outside / "keep.txt").exists())
        self.assertFalse((self.root / "docker-calls").exists())


if __name__ == "__main__":
    unittest.main()
