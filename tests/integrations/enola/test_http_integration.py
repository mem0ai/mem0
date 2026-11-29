"""Run the existing memory behaviour suite against a real resident HTTP server."""

import json
import os
import socket
import subprocess
import time
import unittest

from mem0.integrations.enola.adapter import CodeMemory, IntegrationError
from mem0.integrations.enola.http import HttpEnola

from . import test_integration


class IndexedHttpEnola(HttpEnola):
    """Test operator: index changed fixtures and wait for the server's reload."""

    def __init__(self, cli, url, token):
        super().__init__(cli.repo, url, token, timeout=5)
        self.cli = cli

    def refresh(self):
        self.cli.run("--generate", str(self.cli.repo))
        expected = json.loads((self.cli.repo / ".enola/receipt.json").read_text())["snapshot_id"]
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            try:
                receipt = super().refresh()
                if receipt["snapshot_id"] == expected:
                    return receipt
            except IntegrationError:
                pass
            time.sleep(0.2)
        raise AssertionError("HTTP service did not reload the operator's snapshot")


@unittest.skipUnless(os.environ.get("ENOLA_INTEGRATION_TESTS") == "1", "run the Docker test target")
class HttpIntegrationTests(test_integration.IntegrationTests):
    def setUp(self):
        super().setUp()
        cli = self.enola
        cli.refresh()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.token_file = self.root / "enola-token"
        self.token_file.write_text("a" * 64)
        self.token_file.chmod(0o600)
        self.url = f"http://127.0.0.1:{port}/mcp"
        output = (self.root / "server.log").open("w")
        self.addCleanup(output.close)
        self.server_process = subprocess.Popen(
            [
                cli.executable,
                "serve",
                "--root",
                str(cli.repo),
                "--token-file",
                str(self.token_file),
                "--http",
                f"127.0.0.1:{port}",
                str(cli.repo),
            ],
            cwd=cli.repo,
            env=cli.env,
            stdout=output,
            stderr=output,
        )
        self.addCleanup(self.stop_server)
        self.enola = IndexedHttpEnola(cli, self.url, "a" * 64)
        self.enola.refresh()
        self.adapter = CodeMemory(
            self.memory,
            self.enola,
            user_id="alice",
            repo_key="github.com/acme/payments",
            ledger=self.root / "writes.sqlite",
        )
        self.cli_backend_args = ["--backend", "http", "--enola-url", self.url, "--token-file", str(self.token_file)]

    def stop_server(self):
        self.server_process.terminate()
        try:
            self.server_process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.server_process.kill()
            self.server_process.wait()

    def test_http_requires_authentication(self):
        with self.assertRaises(IntegrationError):
            HttpEnola(self.repo, self.url, "wrong" * 16, timeout=2).refresh()

    def test_real_server_compatibility_preflight(self):
        backend = HttpEnola(self.repo, self.url, "a" * 64)
        self.assertTrue(backend.check_compatibility()["compatible"])
        self.assertTrue(backend.check_compatibility()["cached"])

    def test_client_refresh_does_not_regenerate_the_snapshot(self):
        receipt = self.repo / ".enola/receipt.json"
        previous = receipt.read_bytes()
        direct = HttpEnola(self.repo, self.url, "a" * 64)
        first = direct.refresh()["snapshot_id"]
        self.assertEqual(direct.refresh()["snapshot_id"], first)
        self.assertEqual(receipt.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
