"""Validate base_url at every CLI entry point (#8535).

A missing http(s) scheme used to pass config set silently and then fail every
later command with httpx's raw ``UnsupportedProtocol`` error, mislabeled by
``status``/startup as a "network issue".
"""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from mem0_cli.app import app
from mem0_cli.backend.platform import InvalidBaseUrlError, PlatformBackend, _validate_base_url
from mem0_cli.commands.config_cmd import cmd_config_set
from mem0_cli.config import PlatformConfig


class TestValidateBaseUrl:
    def test_accepts_http_and_https(self):
        assert _validate_base_url("https://api.mem0.ai") == "https://api.mem0.ai"
        assert _validate_base_url("http://localhost:8080") == "http://localhost:8080"

    @pytest.mark.parametrize(
        "bad", ["api.mem0.ai", "", "ftp://api.mem0.ai", "https://", "//api.mem0.ai"]
    )
    def test_rejects_non_http_urls(self, bad):
        with pytest.raises(InvalidBaseUrlError, match="must start with http:// or https://"):
            _validate_base_url(bad)


class TestPlatformBackendConstruction:
    def test_backend_rejects_scheme_less_base_url(self):
        with pytest.raises(InvalidBaseUrlError):
            PlatformBackend(
                PlatformConfig(api_key="k", base_url="api.mem0.ai")
            )

    def test_backend_accepts_valid_base_url(self):
        backend = PlatformBackend(
            PlatformConfig(api_key="k", base_url="https://api.mem0.ai")
        )
        assert backend.base_url == "https://api.mem0.ai"


class TestConfigSet:
    def test_config_set_rejects_scheme_less_base_url(self, capsys):
        with pytest.raises(SystemExit) as exc:
            cmd_config_set("platform.base_url", "api.mem0.ai")
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert "must start with http:// or https://" in captured.err + captured.out

    def test_config_set_accepts_valid_base_url(self):
        cmd_config_set("platform.base_url", "https://api.mem0.ai")


runner = CliRunner()


class TestAppEntrypoints:
    def test_list_command_reports_config_error_not_network_issue(self):
        result = runner.invoke(
            app, ["list", "--api-key", "m0-fake", "--base-url", "api.mem0.ai"]
        )
        assert result.exit_code == 1
        assert "must start with http:// or https://" in result.output
        assert "network issue" not in result.output

    def test_json_status_reports_error_not_success(self):
        result = runner.invoke(
            app,
            ["--json", "status", "--api-key", "m0-fake", "--base-url", "api.mem0.ai"],
        )
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload["status"] == "error"

    def test_valid_base_url_reaches_auth_check(self, monkeypatch):
        # A scheme-valid URL must still behave as before: reach the ping and
        # surface the API-key error, not a config error.
        from mem0_cli.backend.platform import AuthError

        def fake_ping(self, timeout=None):
            raise AuthError("Authentication failed. Your API key may be invalid or expired.")

        monkeypatch.setattr(PlatformBackend, "ping", fake_ping)
        result = runner.invoke(
            app, ["list", "--api-key", "m0-fake", "--base-url", "https://api.mem0.ai"]
        )
        assert result.exit_code == 1
        assert "Invalid or expired API key" in result.output

    def test_env_base_url_also_validated(self, monkeypatch):
        monkeypatch.setenv("MEM0_BASE_URL", "api.mem0.ai")
        result = runner.invoke(app, ["list", "--api-key", "m0-fake"])
        assert result.exit_code == 1
        assert "must start with http:// or https://" in result.output
