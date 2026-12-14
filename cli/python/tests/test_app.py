"""Tests for mem0_cli.app._get_backend_and_config override persistence."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from mem0_cli.app import _get_backend_and_config
from mem0_cli.config import Mem0Config, PlatformConfig, save_config


@pytest.fixture
def stored_config(isolate_config):
    """A config.json holding the user's real (long-lived) credentials."""
    config = Mem0Config()
    config.platform = PlatformConfig(api_key="m0-REAL-KEY")
    save_config(config)
    return isolate_config


@pytest.fixture
def sync_targets(tmp_path, monkeypatch):
    """Patch plugin_sync's ecosystem targets into the temp HOME."""
    claude_settings = tmp_path / "claude" / "settings.json"
    claude_settings.parent.mkdir()
    claude_settings.write_text(json.dumps({"env": {"MEM0_API_KEY": "m0-REAL-KEY"}}))
    bashrc = tmp_path / ".bashrc"
    bashrc.write_text('export MEM0_API_KEY="m0-REAL-KEY"\n')
    monkeypatch.setattr("mem0_cli.plugin_sync._CLAUDE_SETTINGS", claude_settings)
    monkeypatch.setattr("mem0_cli.plugin_sync._SHELL_RCS", [bashrc])
    return claude_settings, bashrc


def _run_with_override(isolate_config, sync_targets, **kwargs):
    """Run _get_backend_and_config with a mocked backend whose ping succeeds."""
    fake_backend = MagicMock()
    fake_backend.ping.return_value = {"user_email": "alice@example.com"}
    with patch("mem0_cli.backend.get_backend", return_value=fake_backend):
        _get_backend_and_config(**kwargs)


class TestOverrideNotPersisted:
    """A per-invocation --api-key / MEM0_API_KEY must not replace the stored key.

    _get_backend_and_config mutates the loaded config with the override, and
    on a ping-derived email change calls save_config() — which writes the
    whole config AND propagates platform.api_key to ~/.claude/settings.json
    and shell rc files via plugin_sync. The user's real key gets overwritten
    everywhere by a throwaway one.
    """

    def test_cli_api_key_not_persisted_to_config_json(self, stored_config, sync_targets):
        _run_with_override(stored_config, sync_targets, api_key="m0-TEMP-KEY")
        data = json.loads((stored_config / "config.json").read_text())
        assert data["platform"]["api_key"] == "m0-REAL-KEY"

    def test_cli_api_key_not_synced_to_claude_settings(self, stored_config, sync_targets):
        claude_settings, _bashrc = sync_targets
        _run_with_override(stored_config, sync_targets, api_key="m0-TEMP-KEY")
        assert json.loads(claude_settings.read_text())["env"]["MEM0_API_KEY"] == "m0-REAL-KEY"

    def test_cli_api_key_not_synced_to_shell_rc(self, stored_config, sync_targets):
        _claude_settings, bashrc = sync_targets
        _run_with_override(stored_config, sync_targets, api_key="m0-TEMP-KEY")
        assert "m0-REAL-KEY" in bashrc.read_text()

    def test_base_url_override_not_persisted(self, stored_config, sync_targets):
        _run_with_override(
            stored_config, sync_targets, api_key=None, base_url="https://proxy.example.com"
        )
        data = json.loads((stored_config / "config.json").read_text())
        assert data["platform"]["base_url"] == "https://api.mem0.ai"

    def test_env_api_key_not_persisted(self, stored_config, sync_targets, monkeypatch):
        # The envvar path lands in the same `api_key` parameter via Typer.
        monkeypatch.setenv("MEM0_API_KEY", "m0-TEMP-KEY")
        _run_with_override(stored_config, sync_targets, api_key="m0-TEMP-KEY")
        data = json.loads((stored_config / "config.json").read_text())
        assert data["platform"]["api_key"] == "m0-REAL-KEY"

    def test_email_still_saved_with_override(self, stored_config, sync_targets):
        # The email refresh itself must keep working even when an override is active.
        _run_with_override(stored_config, sync_targets, api_key="m0-TEMP-KEY")
        data = json.loads((stored_config / "config.json").read_text())
        assert data["platform"]["user_email"] == "alice@example.com"

    def test_stored_key_still_used_when_no_override(self, stored_config, sync_targets):
        # Sanity: without an override, nothing changes and the stored key is untouched.
        _run_with_override(stored_config, sync_targets)
        data = json.loads((stored_config / "config.json").read_text())
        assert data["platform"]["api_key"] == "m0-REAL-KEY"
        assert data["platform"]["user_email"] == "alice@example.com"
