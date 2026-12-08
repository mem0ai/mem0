"""Tests for configuration management."""

from __future__ import annotations

import os

import pytest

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

    def test_corrupt_config_file_recovers_with_defaults(self, isolate_config):
        """A truncated/corrupt config.json must not crash every command.

        The telemetry subprocess and save_config both rewrite config.json;
        an interrupted or concurrent write can leave invalid JSON behind.
        load_config should quarantine the file and fall back to defaults.
        """
        from mem0_cli.config import CONFIG_DIR, CONFIG_FILE, ensure_config_dir

        ensure_config_dir()
        CONFIG_FILE.write_text("{")  # what a mid-write kill leaves behind

        loaded = load_config()  # must not raise
        assert loaded.platform.api_key == ""
        assert loaded.platform.base_url == "https://api.mem0.ai"

        # The corrupt file is preserved for inspection, not deleted.
        backups = list(CONFIG_DIR.glob("config.json.corrupt-*"))
        assert len(backups) == 1
        assert backups[0].read_text() == "{"
        assert not CONFIG_FILE.exists() or CONFIG_FILE.read_text() != "{"

    def test_default_config_has_empty_defaults(self):
        config = Mem0Config()
        assert config.defaults.user_id == ""
        assert config.defaults.agent_id == ""
        assert config.defaults.app_id == ""
        assert config.defaults.run_id == ""


class TestAtomicWriteJson:
    def test_atomic_write_json_roundtrip(self, tmp_path):
        import json

        from mem0_cli.config import atomic_write_json

        target = tmp_path / "config.json"
        atomic_write_json(target, {"a": 1})
        assert json.loads(target.read_text()) == {"a": 1}

    def test_interrupted_write_leaves_previous_file_intact(self, tmp_path):
        """A crash mid-dump must not corrupt the existing file (no tmp leftovers)."""
        import json

        from mem0_cli.config import atomic_write_json

        target = tmp_path / "config.json"
        target.write_text('{"previous": true}')

        def dying_dump(obj, f, **kw):
            f.write("{")  # partial content, as a mid-write kill would leave
            raise RuntimeError("simulated crash mid-write")

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(json, "dump", dying_dump)
            with pytest.raises(RuntimeError):
                atomic_write_json(target, {"a": 1})

        assert json.loads(target.read_text()) == {"previous": True}
        assert not list(tmp_path.glob("*.tmp"))  # temp file cleaned up

    def test_cache_email_failure_preserves_config(self, isolate_config):
        """If the telemetry subprocess dies mid-write, the config must survive."""
        import json

        from mem0_cli.config import CONFIG_FILE, ensure_config_dir
        from mem0_cli.telemetry_sender import _cache_email

        ensure_config_dir()
        CONFIG_FILE.write_text(
            json.dumps(
                {
                    "version": 1,
                    "platform": {"api_key": "m0-real-key", "base_url": "https://api.mem0.ai"},
                }
            )
        )

        def dying_dump(obj, f, **kw):
            f.write("{")
            raise RuntimeError("simulated crash mid-write")

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(json, "dump", dying_dump)
            _cache_email(str(CONFIG_FILE), "user@example.com")  # swallows the error

        cfg = json.loads(CONFIG_FILE.read_text())
        assert cfg["platform"]["api_key"] == "m0-real-key"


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
