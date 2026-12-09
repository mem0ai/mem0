"""Tests for server configuration state atomicity on POST /configure failures.

Regression tests for https://github.com/mem0ai/mem0/issues/8273:
Ensures that if Memory.from_config() fails during update_config() or POST /configure,
_current_config is not mutated, GET /configure continues returning the active config,
and subsequent valid POST /configure calls succeed.
"""

import importlib
import os
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

from fastapi.testclient import TestClient


@pytest.fixture
def isolated_server_state():
    """Import server_state cleanly and reset module globals after the test."""
    import server.server_state as server_state

    old_config = server_state._current_config
    old_memory = server_state._memory_instance
    old_factory = server_state._session_factory
    server_state._session_factory = None

    yield server_state

    server_state._current_config = old_config
    server_state._memory_instance = old_memory
    server_state._session_factory = old_factory


class TestServerStateConfigAtomicity:
    """Unit tests for server_state.update_config and initialize_state."""

    def test_failed_update_config_does_not_mutate_current_config(self, isolated_server_state):
        server_state = isolated_server_state
        good_memory = MagicMock(name="good_memory")
        updated_memory = MagicMock(name="updated_memory")

        def fake_from_config(cfg):
            model = cfg.get("llm", {}).get("config", {}).get("model")
            if model == "invalid-model":
                raise ValueError("Invalid model 'invalid-model'")
            if cfg.get("embedder", {}).get("config", {}).get("model") == "text-embedding-3-large":
                return updated_memory
            return good_memory

        with patch.object(server_state.Memory, "from_config", side_effect=fake_from_config):
            server_state.initialize_state(
                {
                    "llm": {"provider": "openai", "config": {"model": "gpt-5-mini", "temperature": 0.2}},
                    "embedder": {"provider": "openai", "config": {"model": "text-embedding-3-small"}},
                }
            )

            with pytest.raises(ValueError, match="Invalid model 'invalid-model'"):
                server_state.update_config({"llm": {"config": {"model": "invalid-model"}}})

            # Active memory instance and config must remain unchanged.
            assert server_state.get_memory_instance() is good_memory
            assert server_state.get_current_config()["llm"]["config"]["model"] == "gpt-5-mini"

            # Subsequent valid unrelated update must succeed rather than inheriting poisoned config.
            result = server_state.update_config({"embedder": {"config": {"model": "text-embedding-3-large"}}})
            assert server_state.get_memory_instance() is updated_memory
            assert result["llm"]["config"]["model"] == "gpt-5-mini"
            assert result["embedder"]["config"]["model"] == "text-embedding-3-large"

    def test_failed_update_config_does_not_save_overrides(self, isolated_server_state):
        server_state = isolated_server_state
        good_memory = MagicMock(name="good_memory")

        def fake_from_config(cfg):
            if cfg.get("llm", {}).get("provider") == "broken":
                raise RuntimeError("Provider init failed")
            return good_memory

        with (
            patch.object(server_state.Memory, "from_config", side_effect=fake_from_config),
            patch.object(server_state, "_save_overrides") as mock_save,
        ):
            server_state.initialize_state({"llm": {"provider": "openai", "config": {"model": "gpt-5-mini"}}})
            with pytest.raises(RuntimeError, match="Provider init failed"):
                server_state.update_config({"llm": {"provider": "broken"}})

            mock_save.assert_not_called()
            assert server_state.get_current_config()["llm"]["provider"] == "openai"

    def test_failed_initialize_state_leaves_config_and_instance_consistent(self, isolated_server_state):
        server_state = isolated_server_state
        server_state._current_config = {}
        server_state._memory_instance = None

        with patch.object(server_state.Memory, "from_config", side_effect=ValueError("bad startup config")):
            with pytest.raises(ValueError, match="bad startup config"):
                server_state.initialize_state({"llm": {"provider": "openai", "config": {"model": "bad"}}})

        assert server_state.get_current_config() == {}
        with pytest.raises(RuntimeError, match="not been initialized"):
            server_state.get_memory_instance()


class TestConfigureEndpointAtomicity:
    """Integration tests for GET /configure and POST /configure via FastAPI TestClient."""

    def test_failed_post_configure_does_not_poison_get_or_subsequent_post(self):
        good_memory = MagicMock(name="good_memory")
        updated_memory = MagicMock(name="updated_memory")

        def fake_from_config(cfg):
            model = cfg.get("llm", {}).get("config", {}).get("model")
            if model == "invalid-model":
                raise ValueError("Invalid model 'invalid-model'")
            if cfg.get("embedder", {}).get("config", {}).get("model") == "text-embedding-3-large":
                return updated_memory
            return good_memory

        env = {
            "OPENAI_API_KEY": "fake-key",
            "ADMIN_API_KEY": "",
            "AUTH_DISABLED": "true",
            "MEM0_TELEMETRY": "false",
        }
        with patch.dict(os.environ, env, clear=False):
            with patch("mem0.Memory.from_config", side_effect=fake_from_config):
                import server.main as server_main

                importlib.reload(server_main)
                server_main.app.dependency_overrides[server_main.require_admin] = lambda: None
                with patch.object(server_main, "SessionLocal", MagicMock()):
                    client = TestClient(server_main.app, raise_server_exceptions=False)

                    initial_cfg = client.get("/configure")
                    assert initial_cfg.status_code == 200
                    initial_model = initial_cfg.json()["llm"]["config"]["model"]

                    # Failed POST /configure must not mutate the active config.
                    bad_resp = client.post("/configure", json={"llm": {"config": {"model": "invalid-model"}}})
                    assert bad_resp.status_code == 500

                    after_bad_cfg = client.get("/configure")
                    assert after_bad_cfg.status_code == 200
                    assert after_bad_cfg.json()["llm"]["config"]["model"] == initial_model

                    # Subsequent valid POST /configure must succeed.
                    good_resp = client.post(
                        "/configure",
                        json={"embedder": {"config": {"model": "text-embedding-3-large"}}},
                    )
                    assert good_resp.status_code == 200

                    after_good_cfg = client.get("/configure")
                    assert after_good_cfg.status_code == 200
                    assert after_good_cfg.json()["llm"]["config"]["model"] == initial_model
                    assert after_good_cfg.json()["embedder"]["config"]["model"] == "text-embedding-3-large"
