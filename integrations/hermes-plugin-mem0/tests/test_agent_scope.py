"""Offline unit tests for multi-agent identity, retrieval scoping, and bot-turn filtering.

Mirrors the host-stubbed fixture pattern in ``tests/test_plugin.py``: Hermes-only
modules (``agent.*``, ``tools.registry``, ``utils``, ``hermes_constants``) are
mocked so the plugin module can be imported and exercised without Hermes or the
mem0 SDK.
"""

import contextvars
import importlib
import importlib.util
import json
import sys
import threading
import time
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    def spawn(target, *, name):
        return threading.Thread(target=contextvars.copy_context().run, args=(target,), name=name)

    def atomic_write_text(path, value, *, mode):
        path.write_text(value)
        path.chmod(mode)

    modules = {
        "agent.memory_provider": {"MemoryProvider": object, "spawn_context_thread": spawn},
        "agent.secret_scope": {"get_secret": lambda key, default="": default},
        "tools.registry": {"tool_error": lambda message: json.dumps({"error": message})},
        "utils": {
            "read_json_or_empty": lambda path: json.loads(path.read_text()) if path.exists() else {},
            "atomic_json_write": lambda path, value, **kwargs: atomic_write_text(path, json.dumps(value), **kwargs),
            "atomic_write_text": atomic_write_text,
        },
        "hermes_constants": {"get_hermes_home": lambda: tmp_path},
    }
    for name, values in modules.items():
        module = types.ModuleType(name)
        module.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("standalone_mem0", ROOT / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.atexit, "register", lambda *args: None)
    yield module
    for name in list(sys.modules):
        if name.startswith("standalone_mem0."):
            monkeypatch.delitem(sys.modules, name)


def _init_provider(plugin, monkeypatch, tmp_path, config=None, kwargs=None, backend=None):
    """Construct + initialize a provider with a mocked backend and config."""
    monkeypatch.setattr(plugin, "_load_config", lambda: dict(config or {}))
    provider = plugin.Mem0MemoryProvider()
    if backend is None:
        backend = Mock()
        backend.search.return_value = []
    monkeypatch.setattr(provider, "_create_backend", lambda: backend)
    monkeypatch.setattr(provider, "_is_breaker_open", lambda: False)
    provider.initialize("test-session", **(kwargs or {}))
    return provider, backend


def _await_add(backend, timeout=2.0):
    """Wait for a background sync thread to invoke backend.add, then return its call count."""
    deadline = time.time() + timeout
    while not backend.add.called and time.time() < deadline:
        time.sleep(0.02)
    return backend.add.call_count


def _sample_memories():
    return [
        {"id": "a", "memory": "likes tea", "score": 0.9, "agent_id": "hermes", "user_id": "u1"},
        {"id": "b", "memory": "likes coffee", "score": 0.8, "agent_id": "other", "user_id": "u1"},
        {"id": "c", "memory": "likes juice", "score": 0.7, "metadata": {"agent_id": "hermes"}, "user_id": "u1"},
        {"id": "d", "memory": "likes water", "score": 0.6, "metadata": {"agent_id": "other"}, "user_id": "u1"},
        {"id": "e", "memory": "legacy fact", "score": 0.5, "user_id": "u1"},  # no agent_id anywhere
    ]


# ---- agent_id resolution (4-level precedence) ----

def test_agent_id_explicit_config_wins(plugin, monkeypatch, tmp_path):
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"agent_id": "bob"}, kwargs={"agent_identity": "alice"},
    )
    assert provider._agent_id == "bob"


def test_agent_id_kwargs_identity_when_config_default(plugin, monkeypatch, tmp_path):
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"agent_id": "hermes"}, kwargs={"agent_identity": "alice"},
    )
    assert provider._agent_id == "alice"


def test_agent_id_profile_dir_name(plugin, monkeypatch, tmp_path):
    profile_home = tmp_path / "profiles" / "work-agent"
    profile_home.mkdir(parents=True)
    monkeypatch.setattr(sys.modules["hermes_constants"], "get_hermes_home", lambda: profile_home)
    provider, _ = _init_provider(plugin, monkeypatch, tmp_path, config={"agent_id": "hermes"}, kwargs={})
    assert provider._agent_id == "work-agent"


def test_agent_id_fallback_hermes(plugin, monkeypatch, tmp_path):
    profile_home = tmp_path / "profiles" / "hermes"
    profile_home.mkdir(parents=True)
    monkeypatch.setattr(sys.modules["hermes_constants"], "get_hermes_home", lambda: profile_home)
    provider, _ = _init_provider(plugin, monkeypatch, tmp_path, config={"agent_id": "hermes"}, kwargs={})
    assert provider._agent_id == "hermes"


# ---- identity_signature() ----

def test_identity_signature_change_detection(plugin, monkeypatch, tmp_path):
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"mode": "platform", "user_id": "u1", "agent_id": "bob", "agent_scope": "strict"},
    )
    sig1 = provider.identity_signature()
    assert sig1 == ("platform", "u1", "bob", "strict")
    assert len(sig1) == 4  # mode, user_id, agent_id, agent_scope

    provider2, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"mode": "platform", "user_id": "u1", "agent_id": "carol", "agent_scope": "global"},
    )
    sig2 = provider2.identity_signature()
    assert sig2 != sig1
    assert sig2 == ("platform", "u1", "carol", "global")


# ---- retrieval scopes ----

def test_search_global_returns_all(plugin, monkeypatch, tmp_path):
    memories = _sample_memories()
    backend = Mock()
    backend.search.return_value = memories
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"agent_scope": "global", "user_id": "u1"}, kwargs={"agent_identity": "hermes"}, backend=backend,
    )
    out = provider._search("q", top_k=10)
    assert out == memories
    backend.search.assert_called_once_with("q", filters={"user_id": "u1"}, top_k=10, rerank=False)


def test_search_boost_reorders_agent_hits(plugin, monkeypatch, tmp_path):
    backend = Mock()
    backend.search.return_value = [dict(r) for r in _sample_memories()]
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"agent_scope": "boost", "agent_boost": "1.1", "user_id": "u1"},
        kwargs={"agent_identity": "hermes"}, backend=backend,
    )
    out = provider._search("q", top_k=10)
    order = [r["id"] for r in out]
    # boosted agent hits: a 0.9->0.99, c 0.7->0.77; others b 0.8, d 0.6, e 0.5
    assert order == ["a", "b", "c", "d", "e"]
    boosted = {r["id"]: r["score"] for r in out}
    assert boosted["a"] == pytest.approx(0.99)
    assert boosted["c"] == pytest.approx(0.77)


def test_search_strict_filters_agent(plugin, monkeypatch, tmp_path):
    memories = _sample_memories()
    backend = Mock()
    backend.search.return_value = memories
    provider, _ = _init_provider(
        plugin, monkeypatch, tmp_path,
        config={"agent_scope": "strict", "user_id": "u1"},
        kwargs={"agent_identity": "hermes"}, backend=backend,
    )
    out = provider._search("q", top_k=10)
    ids = {r["id"] for r in out}
    assert ids == {"a", "c"}  # top-level agent_id and metadata.agent_id both match
    assert len(out) <= 10
    # expanded candidate fetch: top_k * 5, capped at 50
    backend.search.assert_called_once_with("q", filters={"user_id": "u1"}, top_k=50, rerank=False)


# ---- bot-turn filtering ----

def _bot_turn_provider(plugin, monkeypatch, tmp_path, **config_overrides):
    config = {"agent_id": "support-bot", "sync_skip_bot_turns": "true", "user_id": "u1"}
    config.update(config_overrides)
    backend = Mock()
    backend.search.return_value = []
    return _init_provider(plugin, monkeypatch, tmp_path, config=config, backend=backend)


def test_sync_turn_skips_other_bot(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.sync_turn("hello", "hi", turn_author="other-bot")
    backend.add.assert_not_called()


def test_sync_turn_extracts_own_turn(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.sync_turn("hello", "hi", turn_author="support-bot")
    assert _await_add(backend) == 1
    assert backend.add.call_args.kwargs["metadata"]["agent_id"] == "support-bot"
    assert backend.add.call_args.kwargs["agent_id"] == "support-bot"


def test_sync_turn_not_skipped_when_disabled(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path, sync_skip_bot_turns="false")
    provider.sync_turn("hello", "hi", turn_author="other-bot")
    assert _await_add(backend) == 1


def test_sync_turn_human_turn_not_skipped(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.sync_turn("hello", "hi")  # no turn_author, author_is_bot unset -> human
    assert _await_add(backend) == 1


def test_sync_turn_skips_unnamed_bot_flag(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.on_turn_start(1, "hi", author_is_bot=True)  # unnamed bot turn
    provider.sync_turn("hello", "hi")
    backend.add.assert_not_called()


def test_sync_turn_author_is_bot_own_turn_not_skipped(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.on_turn_start(1, "hi", author_is_bot=True, turn_author="support-bot")
    provider.sync_turn("hello", "hi", turn_author="support-bot")
    assert _await_add(backend) == 1


def test_sync_turn_uses_stored_turn_author(plugin, monkeypatch, tmp_path):
    provider, backend = _bot_turn_provider(plugin, monkeypatch, tmp_path)
    provider.on_turn_start(1, "hi", turn_author="other-bot")  # stored, not passed to sync_turn
    provider.sync_turn("hello", "hi")
    backend.add.assert_not_called()


# ---- on_profile_created bootstrap ----

def test_on_profile_created_bootstraps_from_default(plugin, monkeypatch, tmp_path):
    home = tmp_path / "profiles"
    (home / "default").mkdir(parents=True)
    (home / "default" / "mem0.json").write_text(
        json.dumps({"mode": "oss", "user_id": "u1", "agent_id": "default", "oss": {}})
    )
    provider = plugin.Mem0MemoryProvider()
    provider.on_profile_created("work-agent", str(home))
    dest = home / "work-agent" / "mem0.json"
    assert dest.exists()
    data = json.loads(dest.read_text())
    assert data["agent_id"] == "work-agent"
    assert data["user_id"] == "u1"  # other keys preserved
    assert dest.stat().st_mode & 0o777 == 0o600


def test_on_profile_created_never_overwrites(plugin, monkeypatch, tmp_path):
    home = tmp_path / "profiles"
    (home / "default").mkdir(parents=True)
    (home / "default" / "mem0.json").write_text(json.dumps({"agent_id": "default"}))
    (home / "existing").mkdir(parents=True)
    (home / "existing" / "mem0.json").write_text(json.dumps({"agent_id": "pre-existing"}))
    provider = plugin.Mem0MemoryProvider()
    provider.on_profile_created("existing", str(home))
    assert json.loads((home / "existing" / "mem0.json").read_text())["agent_id"] == "pre-existing"


def test_on_profile_created_no_default_source_creates_nothing(plugin, monkeypatch, tmp_path):
    home = tmp_path / "profiles"
    provider = plugin.Mem0MemoryProvider()
    provider.on_profile_created("work-agent", str(home))
    assert not (home / "work-agent").exists()


# ---- config schema ----

def test_get_config_schema_includes_new_keys(plugin, monkeypatch, tmp_path):
    monkeypatch.setattr(plugin, "_load_config", lambda: {"mode": "platform"})
    provider = plugin.Mem0MemoryProvider()
    schema = {field["key"]: field for field in provider.get_config_schema()}
    assert schema["agent_scope"]["default"] == "global"
    assert schema["agent_scope"]["choices"] == ["global", "boost", "strict"]
    assert schema["agent_boost"]["default"] == "1.1"
    assert schema["sync_skip_bot_turns"]["default"] == "true"
    assert schema["sync_skip_bot_turns"]["choices"] == ["true", "false"]
