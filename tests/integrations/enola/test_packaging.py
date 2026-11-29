"""The released Mem0 wheel must carry the adapter and optional dependencies."""

import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from email.parser import BytesParser
from pathlib import Path

from packaging.requirements import Requirement


@unittest.skipUnless(os.environ.get("ENOLA_WHEEL_TESTS") == "1", "build a wheel and enable ENOLA_WHEEL_TESTS")
class PackagingTests(unittest.TestCase):
    def test_wheel_ships_the_importable_adapter_and_opt_in_dependencies(self):
        wheels = list((Path(__file__).resolve().parents[3] / "dist").glob("mem0ai-*.whl"))
        self.assertEqual(len(wheels), 1, "Build the checkout's wheel before testing distribution")
        with zipfile.ZipFile(wheels[0]) as wheel, tempfile.TemporaryDirectory() as directory:
            names = wheel.namelist()
            self.assertIn("mem0/integrations/enola/adapter.py", names)
            metadata_path = next(name for name in names if name.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(wheel.read(metadata_path))
            requirements = [Requirement(value) for value in metadata.get_all("Requires-Dist", [])]
            for name in ("enola-cli",):
                requirement = next(item for item in requirements if item.name == name)
                self.assertIsNotNone(requirement.marker)
                self.assertFalse(requirement.marker.evaluate({"extra": ""}))
                self.assertTrue(requirement.marker.evaluate({"extra": "enola"}))
            wheel.extractall(directory)
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    "import sys; sys.path.insert(0, sys.argv[1]); "
                    "import mem0.integrations.enola as integration; "
                    "assert integration.__file__.startswith(sys.argv[1]); "
                    "assert all(hasattr(integration, name) for name in "
                    "('EnolaImporter', 'Snapshot', 'generate_snapshot', 'read_snapshot', 'IntegrationError'))",
                    directory,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
