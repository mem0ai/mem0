"""Regression tests for the wildcard bypass of the admin gate on memory listing (issue #8113).

GET /memories without an identifier is admin only, but a non-admin could pass
user_id="*" (or the same in /search filters) to get the same cross-user rows,
because the vector stores expand "*" to "any value". A wildcard-only scope must
be treated like no scope at all.
"""

import os
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# server/ modules use bare imports (from auth import ...), so the server
# directory itself must be importable, mirroring how it runs in Docker.
_SERVER_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "server")
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

os.environ.setdefault("JWT_SECRET", "test-secret-not-used-for-signing-here")
os.environ.setdefault("OPENAI_API_KEY", "fake-key")

# main.py builds a Memory at import time; keep it off any real backend.
with patch("mem0.Memory.from_config", return_value=MagicMock()):
    import main as server_main  # noqa: E402
from auth import verify_auth  # noqa: E402
from models import User  # noqa: E402


def _user(role):
    return User(id=uuid.uuid4(), name=role, email=f"{role}@example.com", password_hash="x", role=role)


@pytest.fixture
def memory(monkeypatch):
    instance = MagicMock()
    instance.get_all.return_value = {"results": []}
    instance.search.return_value = {"results": []}
    instance.vector_store.list.return_value = [[]]
    monkeypatch.setattr(server_main, "get_memory_instance", lambda: instance)
    return instance


def _client_as(role, auth_type="bearer"):
    user = _user(role) if role else None

    def _override(request: Request):
        request.state.auth_type = auth_type
        return user

    server_main.app.dependency_overrides[verify_auth] = _override
    return TestClient(server_main.app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    server_main.app.dependency_overrides.clear()


# --- GET /memories ---------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"user_id": "*"},
        {"agent_id": "*"},
        {"run_id": "*"},
        {"user_id": " * "},
        {"user_id": "*", "agent_id": "*"},
    ],
)
def test_non_admin_wildcard_listing_is_forbidden(memory, params):
    resp = _client_as("member").get("/memories", params=params)
    assert resp.status_code == 403
    memory.get_all.assert_not_called()


def test_non_admin_unfiltered_listing_still_forbidden(memory):
    resp = _client_as("member").get("/memories")
    assert resp.status_code == 403
    memory.vector_store.list.assert_not_called()


def test_non_admin_scoped_listing_still_allowed(memory):
    resp = _client_as("member").get("/memories", params={"user_id": "alice"})
    assert resp.status_code == 200
    assert memory.get_all.call_args.kwargs["filters"] == {"user_id": "alice"}


def test_wildcard_mixed_with_real_identifier_is_scoped(memory):
    resp = _client_as("member").get("/memories", params={"user_id": "*", "agent_id": "bot-1"})
    assert resp.status_code == 200
    assert memory.get_all.call_args.kwargs["filters"] == {"user_id": "*", "agent_id": "bot-1"}


@pytest.mark.parametrize("role,auth_type", [("admin", "bearer"), (None, "admin_api_key"), (None, "disabled")])
def test_admin_wildcard_listing_still_allowed(memory, role, auth_type):
    resp = _client_as(role, auth_type).get("/memories", params={"user_id": "*"})
    assert resp.status_code == 200
    assert memory.get_all.call_args.kwargs["filters"] == {"user_id": "*"}
    memory.vector_store.list.assert_not_called()


# --- POST /search ----------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"query": "q", "filters": {"user_id": "*"}},
        {"query": "q", "filters": {"agent_id": "*", "run_id": "*"}},
        {"query": "q", "user_id": "*"},
    ],
)
def test_non_admin_wildcard_search_is_forbidden(memory, body):
    resp = _client_as("member").post("/search", json=body)
    assert resp.status_code == 403
    memory.search.assert_not_called()


def test_non_admin_scoped_search_still_allowed(memory):
    resp = _client_as("member").post("/search", json={"query": "q", "filters": {"user_id": "alice"}})
    assert resp.status_code == 200
    memory.search.assert_called_once()


def test_search_without_identifier_is_left_to_sdk_validation(memory):
    memory.search.side_effect = ValueError("filters must contain at least one of: user_id, agent_id, run_id.")
    resp = _client_as("member").post("/search", json={"query": "q", "filters": {"topic": "x"}})
    assert resp.status_code == 400


def test_admin_wildcard_search_still_allowed(memory):
    resp = _client_as("admin").post("/search", json={"query": "q", "filters": {"user_id": "*"}})
    assert resp.status_code == 200
    assert memory.search.call_args.kwargs["filters"] == {"user_id": "*"}
