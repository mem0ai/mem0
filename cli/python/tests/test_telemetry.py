"""Tests for telemetry subprocess secret handling."""

from __future__ import annotations

import io
import json
import subprocess
import sys

from mem0_cli.config import Mem0Config, save_config
from mem0_cli.telemetry import capture_event
from mem0_cli.telemetry_sender import _load_context


class _CaptureStdin:
    def __init__(self):
        self.buffer = ""
        self.closed = False

    def write(self, value: str) -> None:
        self.buffer += value

    def close(self) -> None:
        self.closed = True


class _DummyProcess:
    def __init__(self):
        self.stdin = _CaptureStdin()


def test_capture_event_writes_context_to_stdin_not_argv(isolate_config, monkeypatch):
    config = Mem0Config()
    config.platform.api_key = "m0-test-secret"
    config.telemetry.anonymous_id = "cli-anon-test"
    save_config(config)

    captured: dict[str, object] = {}
    proc = _DummyProcess()

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return proc

    monkeypatch.setattr("mem0_cli.telemetry.subprocess.Popen", fake_popen)

    capture_event("unit_test_event", {"case": "stdin-secret"})

    argv = captured["args"]
    assert argv == [sys.executable, "-m", "mem0_cli.telemetry_sender"]
    assert all("m0-test-secret" not in arg for arg in argv)

    kwargs = captured["kwargs"]
    assert kwargs["stdin"] == subprocess.PIPE
    assert kwargs["text"] is True

    ctx = json.loads(proc.stdin.buffer)
    assert ctx["mem0_api_key"] == "m0-test-secret"
    assert ctx["payload"]["event"] == "unit_test_event"

    assert proc.stdin.closed


def test_load_context_reads_from_stdin(monkeypatch):
    monkeypatch.setattr("sys.argv", ["telemetry_sender"])
    monkeypatch.setattr("sys.stdin", io.StringIO('{"payload": {"event": "stdin"}}'))

    ctx = _load_context()

    assert ctx["payload"]["event"] == "stdin"


def test_load_context_falls_back_to_argv(monkeypatch):
    monkeypatch.setattr("sys.argv", ["telemetry_sender", '{"payload": {"event": "argv"}}'])
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    ctx = _load_context()

    assert ctx["payload"]["event"] == "argv"


def test_whoami_fires_no_telemetry(monkeypatch):
    """`mem0 whoami` is documented as "No network call", so it must not spawn telemetry."""
    from typer.testing import CliRunner

    from mem0_cli import app as app_module

    fired: list[str] = []
    monkeypatch.setattr(app_module, "_fire_telemetry", lambda name, extra=None: fired.append(name))
    monkeypatch.setattr("mem0_cli.commands.whoami_cmd.run_whoami", lambda: None)

    result = CliRunner().invoke(app_module.app, ["whoami"])

    assert result.exit_code == 0, result.output
    assert fired == []


def test_other_commands_still_fire_telemetry(monkeypatch):
    from typer.testing import CliRunner

    from mem0_cli import app as app_module

    fired: list[str] = []
    monkeypatch.setattr(app_module, "_fire_telemetry", lambda name, extra=None: fired.append(name))
    monkeypatch.setattr("mem0_cli.commands.identify_cmd.run_identify", lambda name: None)

    result = CliRunner().invoke(app_module.app, ["identify", "claude-code"])

    assert result.exit_code == 0, result.output
    assert fired == ["identify"]
