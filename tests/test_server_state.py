"""Regression tests for atomic configuration state transitions in server/server_state.py."""

import importlib
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

SERVER_DIR = str(Path(__file__).resolve().parent.parent / "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

import server_state  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_server_state():
    orig_config = server_state._current_config
    orig_memory = server_state._memory_instance
    orig_factory = server_state._session_factory
    try:
        server_state._current_config = {}
        server_state._memory_instance = None
        server_state._session_factory = None
        yield
    finally:
        server_state._current_config = orig_config
        server_state._memory_instance = orig_memory
        server_state._session_factory = orig_factory


def _base_config():
    return {
        "version": "v1.1",
        "llm": {"provider": "openai", "config": {"model": "gpt-5-mini", "temperature": 0.2}},
        "embedder": {"provider": "openai", "config": {"model": "text-embedding-3-small"}},
    }


def test_update_config_failure_preserves_state_and_allows_subsequent_update():
    attempted_models = []

    def fake_from_config(cfg):
        model = cfg.get("llm", {}).get("config", {}).get("model")
        attempted_models.append(model)
        if model == "invalid-model":
            raise ValueError("Invalid model 'invalid-model'")
        return MagicMock(name=f"Memory({model})")

    with (
        patch.object(server_state.Memory, "from_config", side_effect=fake_from_config),
        patch.object(server_state, "_save_overrides") as mock_save,
    ):
        server_state.initialize_state(_base_config())
        initial_memory = server_state.get_memory_instance()

        with pytest.raises(ValueError, match="invalid-model"):
            server_state.update_config({"llm": {"config": {"model": "invalid-model"}}})

        # Active instance, reported config, and persisted overrides must remain unchanged.
        assert server_state.get_memory_instance() is initial_memory
        assert server_state.get_current_config()["llm"]["config"]["model"] == "gpt-5-mini"
        mock_save.assert_not_called()

        # A subsequent valid update must merge onto the last good config and succeed.
        updated = server_state.update_config({"embedder": {"config": {"model": "text-embedding-3-large"}}})
        assert updated["llm"]["config"]["model"] == "gpt-5-mini"
        assert updated["embedder"]["config"]["model"] == "text-embedding-3-large"
        assert server_state.get_current_config() == updated
        assert server_state.get_memory_instance() is not initial_memory
        mock_save.assert_called_once()


def test_initialize_state_failure_does_not_overwrite_existing_config():
    initial_memory = MagicMock(name="initial")

    with patch.object(server_state.Memory, "from_config", return_value=initial_memory):
        server_state.initialize_state(_base_config())

    with patch.object(server_state.Memory, "from_config", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError, match="boom"):
            server_state.initialize_state({"llm": {"provider": "openai", "config": {"model": "broken"}}})

    assert server_state.get_memory_instance() is initial_memory
    assert server_state.get_current_config()["llm"]["config"]["model"] == "gpt-5-mini"


def test_post_configure_failure_does_not_poison_get_configure():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    attempted_models = []

    def fake_from_config(cfg):
        model = cfg.get("llm", {}).get("config", {}).get("model")
        attempted_models.append(model)
        if model == "invalid-model":
            raise ValueError("Invalid model 'invalid-model'")
        return MagicMock(name=f"Memory({model})")

    with (
        patch.dict(os.environ, {"OPENAI_API_KEY": "fake-key", "ADMIN_API_KEY": "", "AUTH_DISABLED": "true"}),
        patch("mem0.Memory.from_config", side_effect=fake_from_config),
    ):
        import server.main as server_main

        importlib.reload(server_main)
        server_main.app.dependency_overrides[server_main.require_admin] = lambda: None
        try:
            with patch.object(server_main, "_persist_request_log"):
                client = TestClient(server_main.app, raise_server_exceptions=False)

                before = client.get("/configure")
                assert before.status_code == 200
                original_model = before.json()["llm"]["config"]["model"]

                bad = client.post("/configure", json={"llm": {"config": {"model": "invalid-model"}}})
                assert bad.status_code == 500
                assert "invalid-model" in attempted_models

                after_bad = client.get("/configure")
                assert after_bad.status_code == 200
                assert after_bad.json()["llm"]["config"]["model"] == original_model

                good = client.post("/configure", json={"embedder": {"config": {"model": "text-embedding-3-large"}}})
                assert good.status_code == 200

                after_good = client.get("/configure")
                assert after_good.status_code == 200
                assert after_good.json()["llm"]["config"]["model"] == original_model
                assert after_good.json()["embedder"]["config"]["model"] == "text-embedding-3-large"
        finally:
            server_main.app.dependency_overrides.clear()
