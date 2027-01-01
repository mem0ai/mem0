"""Tests for configuration management."""

from __future__ import annotations

import os

from mem0_cli.config import (
    Mem0Config,
    get_nested_value,
    load_config,
    redact_key,
    save_config,
    set_nested_value,
)


class TestRedactKey:
    def test_empty_key(self):
        assert redact_key("") == "(not set)"

    def test_short_key(self):
        assert redact_key("abc") == "ab***"

    def test_normal_key(self):
        result = redact_key("m0-abcdefgh12345678")
        assert result == "m0-a...5678"
        assert "abcdefgh" not in result

    def test_exact_8_chars(self):
        # 8 chars is <= 8, so it gets the short redaction
        assert redact_key("12345678") == "12***"


class TestConfig:
    def test_default_config(self):
        config = Mem0Config()
        assert config.platform.base_url == "https://api.mem0.ai"
        assert config.platform.api_key == ""

    def test_save_and_load(self, isolate_config):
        config = Mem0Config()
        config.platform.api_key = "m0-test-key"

        save_config(config)

        loaded = load_config()
        assert loaded.platform.api_key == "m0-test-key"

    def test_env_var_override(self, isolate_config, monkeypatch):
        config = Mem0Config()
        config.platform.api_key = "file-key"
        save_config(config)

        monkeypatch.setenv("MEM0_API_KEY", "env-key")
        loaded = load_config()
        assert loaded.platform.api_key == "env-key"

    def test_load_nonexistent_config(self, isolate_config):
        config = load_config()
        assert config.platform.api_key == ""

    def test_config_file_permissions(self, isolate_config):
        config = Mem0Config()
        config.platform.api_key = "secret"
        save_config(config)

        from mem0_cli.config import CONFIG_FILE

        mode = os.stat(CONFIG_FILE).st_mode & 0o777
        if os.name != "nt":
            assert mode == 0o600

    def test_defaults_save_and_load(self, isolate_config):
        config = Mem0Config()
        config.defaults.user_id = "alice"
        config.defaults.agent_id = "support-bot"
        config.defaults.app_id = "my-app"
        config.defaults.run_id = "run-001"

        save_config(config)
        loaded = load_config()

        assert loaded.defaults.user_id == "alice"
        assert loaded.defaults.agent_id == "support-bot"
        assert loaded.defaults.app_id == "my-app"
        assert loaded.defaults.run_id == "run-001"

    def test_defaults_env_var_override(self, isolate_config, monkeypatch):
        config = Mem0Config()
        config.defaults.user_id = "file-user"
        save_config(config)

        monkeypatch.setenv("MEM0_USER_ID", "env-user")
        monkeypatch.setenv("MEM0_AGENT_ID", "env-agent")
        loaded = load_config()
        assert loaded.defaults.user_id == "env-user"
        assert loaded.defaults.agent_id == "env-agent"

    def test_backward_compat_no_defaults_key(self, isolate_config):
        """Old config files without 'defaults' key should load fine."""
        import json

        from mem0_cli.config import CONFIG_FILE, ensure_config_dir

        ensure_config_dir()
        # Write a config without the "defaults" key
        data = {
            "version": 1,
            "platform": {"api_key": "m0-test", "base_url": "https://api.mem0.ai"},
        }
        with open(CONFIG_FILE, "w") as f:
            json.dump(data, f)

        loaded = load_config()
        assert loaded.platform.api_key == "m0-test"
        assert loaded.defaults.user_id == ""
        assert loaded.defaults.agent_id == ""

    def test_default_config_has_empty_defaults(self):
        config = Mem0Config()
        assert config.defaults.user_id == ""
        assert config.defaults.agent_id == ""
        assert config.defaults.app_id == ""
        assert config.defaults.run_id == ""


class TestNestedAccess:
    def test_get_nested_value(self):
        config = Mem0Config()
        config.platform.api_key = "test-key"
        assert get_nested_value(config, "platform.api_key") == "test-key"

    def test_get_nonexistent_key(self):
        config = Mem0Config()
        assert get_nested_value(config, "nonexistent.key") is None

    def test_set_nested_value(self):
        config = Mem0Config()
        assert set_nested_value(config, "platform.api_key", "new-key")
        assert config.platform.api_key == "new-key"

    def test_set_int_value_rejects_invalid_input(self):
        config = Mem0Config()
        assert set_nested_value(config, "version", "abc") is False
        assert config.version == 1

    def test_set_nonexistent_key(self):
        config = Mem0Config()
        assert set_nested_value(config, "nonexistent.key", "val") is False

    def test_get_defaults_user_id(self):
        config = Mem0Config()
        config.defaults.user_id = "alice"
        assert get_nested_value(config, "defaults.user_id") == "alice"

    def test_set_defaults_user_id(self):
        config = Mem0Config()
        assert set_nested_value(config, "defaults.user_id", "bob")
        assert config.defaults.user_id == "bob"


class TestResolveIds:
    def test_cli_flag_overrides_default(self):
        from mem0_cli.app import _resolve_ids

        config = Mem0Config()
        config.defaults.user_id = "default-user"
        ids = _resolve_ids(
            config,
            user_id="cli-user",
            agent_id=None,
        )
        assert ids["user_id"] == "cli-user"

    def test_default_used_when_flag_is_none(self):
        from mem0_cli.app import _resolve_ids

        config = Mem0Config()
        config.defaults.user_id = "default-user"
        config.defaults.agent_id = "default-agent"
        ids = _resolve_ids(config, user_id=None, agent_id=None)
        assert ids["user_id"] == "default-user"
        assert ids["agent_id"] == "default-agent"

    def test_none_when_neither_set(self):
        from mem0_cli.app import _resolve_ids

        config = Mem0Config()
        ids = _resolve_ids(config, user_id=None, agent_id=None)
        assert ids["user_id"] is None
        assert ids["agent_id"] is None
        assert ids["app_id"] is None
        assert ids["run_id"] is None

    def test_empty_string_treated_as_unset(self):
        from mem0_cli.app import _resolve_ids

        config = Mem0Config()
        config.defaults.user_id = ""
        ids = _resolve_ids(config, user_id=None)
        assert ids["user_id"] is None


# ── Cache refreshes must not persist env credentials (#8079) ───────────────


def _write_disk_config(api_key: str = "m0-disk-key", email: str = "old@example.com") -> None:
    from mem0_cli.config import Mem0Config, save_config

    config = Mem0Config()
    config.platform.api_key = api_key
    config.platform.user_email = email
    save_config(config, sync_plugins=False)


def _read_disk_config() -> dict:
    import json

    from mem0_cli import config as config_module

    return json.loads(config_module.CONFIG_FILE.read_text())


def _patch_backend(monkeypatch, email: str):
    from unittest.mock import MagicMock

    backend = MagicMock()
    backend.ping.return_value = {"user_email": email}
    monkeypatch.setattr("mem0_cli.backend.get_backend", lambda config: backend)


def test_email_refresh_does_not_persist_env_credentials(monkeypatch):
    from unittest.mock import MagicMock

    from mem0_cli.app import _get_backend_and_config

    _write_disk_config()
    monkeypatch.setenv("MEM0_API_KEY", "m0-env-key")
    monkeypatch.setenv("MEM0_BASE_URL", "https://env.example.com")
    sync = MagicMock()
    monkeypatch.setattr("mem0_cli.plugin_sync.sync_api_key", sync)
    _patch_backend(monkeypatch, "new@example.com")

    _, config = _get_backend_and_config()

    assert config.platform.api_key == "m0-env-key"  # still used for this run
    platform = _read_disk_config()["platform"]
    # The email belongs to the env key's account, not the on-disk key's.
    assert platform["user_email"] == "old@example.com"
    assert platform["api_key"] == "m0-disk-key"
    assert platform["base_url"] == "https://api.mem0.ai"
    sync.assert_not_called()


def test_email_refresh_does_not_persist_api_key_flag(monkeypatch):
    from unittest.mock import MagicMock

    from mem0_cli.app import _get_backend_and_config

    _write_disk_config()
    sync = MagicMock()
    monkeypatch.setattr("mem0_cli.plugin_sync.sync_api_key", sync)
    _patch_backend(monkeypatch, "new@example.com")

    _get_backend_and_config(api_key="m0-flag-key", base_url="https://flag.example.com")

    platform = _read_disk_config()["platform"]
    assert platform["user_email"] == "old@example.com"
    assert platform["api_key"] == "m0-disk-key"
    assert platform["base_url"] == "https://api.mem0.ai"
    sync.assert_not_called()


def test_telemetry_anonymous_id_does_not_persist_env_credentials(monkeypatch):
    from unittest.mock import MagicMock

    from mem0_cli.telemetry import _get_or_create_anonymous_id

    _write_disk_config()
    monkeypatch.setenv("MEM0_API_KEY", "m0-env-key")
    sync = MagicMock()
    monkeypatch.setattr("mem0_cli.plugin_sync.sync_api_key", sync)

    anon_id = _get_or_create_anonymous_id()

    data = _read_disk_config()
    assert data["telemetry"]["anonymous_id"] == anon_id
    assert data["platform"]["api_key"] == "m0-disk-key"
    sync.assert_not_called()


def test_explicit_save_config_still_syncs_plugins(monkeypatch):
    from unittest.mock import MagicMock

    from mem0_cli.config import Mem0Config, save_config

    sync = MagicMock()
    monkeypatch.setattr("mem0_cli.plugin_sync.sync_api_key", sync)
    config = Mem0Config()
    config.platform.api_key = "m0-new-key"

    save_config(config)

    sync.assert_called_once_with("m0-new-key")


def test_email_refresh_caches_email_for_on_disk_key(monkeypatch):
    from mem0_cli.app import _get_backend_and_config

    _write_disk_config()
    _patch_backend(monkeypatch, "new@example.com")

    _get_backend_and_config()

    platform = _read_disk_config()["platform"]
    assert platform["user_email"] == "new@example.com"
    assert platform["api_key"] == "m0-disk-key"


def test_env_key_email_does_not_change_later_distinct_id(monkeypatch):
    from mem0_cli.app import _get_backend_and_config
    from mem0_cli.telemetry import _get_distinct_id

    _write_disk_config(email="alice@example.com")
    monkeypatch.setenv("MEM0_API_KEY", "m0-key-of-bob")
    _patch_backend(monkeypatch, "bob@example.com")

    _get_backend_and_config()

    monkeypatch.delenv("MEM0_API_KEY")
    assert _get_distinct_id() == "alice@example.com"


def test_sender_cache_email_skips_non_disk_key(tmp_path):
    import json

    from mem0_cli.telemetry_sender import _cache_email

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"platform": {"api_key": "m0-disk-key", "user_email": "old@x.com"}}))

    _cache_email(str(path), "new@x.com", "m0-env-key")
    assert json.loads(path.read_text())["platform"]["user_email"] == "old@x.com"

    _cache_email(str(path), "new@x.com", "m0-disk-key")
    assert json.loads(path.read_text())["platform"]["user_email"] == "new@x.com"
