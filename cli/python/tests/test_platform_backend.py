"""Tests for the Platform backend (mem0 Platform API client)."""

from __future__ import annotations

from unittest.mock import patch

from mem0_cli.backend.platform import PlatformBackend
from mem0_cli.config import PlatformConfig


def _make_backend() -> PlatformBackend:
    # api_key/base_url are only used to build the httpx client; every test here
    # patches _request, so no real network calls are made.
    return PlatformBackend(PlatformConfig(api_key="test-key", base_url="https://api.mem0.ai"))


class TestDeleteEntities:
    def test_multiple_entities_returns_all_results(self):
        backend = _make_backend()
        responses = {
            "/v2/entities/user/alice/": {"message": "user deleted"},
            "/v2/entities/agent/bob/": {"message": "agent deleted"},
        }
        with patch.object(backend, "_request") as mock_request:
            mock_request.side_effect = lambda method, path, **kw: responses[path]
            result = backend.delete_entities(user_id="alice", agent_id="bob")

        # Regression: previously only the last entity's response survived.
        assert result == {
            "user": {"message": "user deleted"},
            "agent": {"message": "agent deleted"},
        }
        assert mock_request.call_count == 2

    def test_single_entity_keyed_by_type(self):
        backend = _make_backend()
        with patch.object(backend, "_request", return_value={"message": "user deleted"}):
            result = backend.delete_entities(user_id="alice")
        assert result == {"user": {"message": "user deleted"}}

    def test_no_entities_raises(self):
        backend = _make_backend()
        import pytest

        with pytest.raises(ValueError):
            backend.delete_entities()


class TestSearchEntityIdsWithFilter:
    def test_user_id_kept_when_filter_has_and(self):
        # Regression: --filter with a top-level "AND" used to return early and
        # drop user_id/agent_id/run_id entirely, silently widening the search
        # across every user (the app.py search example combines exactly these).
        backend = _make_backend()
        with patch.object(backend, "_request", return_value={"results": []}) as mock_request:
            backend.search(
                "invoices",
                user_id="alice",
                filters={"AND": [{"categories": {"in": ["work"]}}]},
            )

        filters = mock_request.call_args.kwargs["json"]["filters"]
        assert {"user_id": "alice"} in filters["AND"]
        assert {"categories": {"in": ["work"]}} in filters["AND"]

    def test_user_id_kept_when_filter_has_or(self):
        # A top-level "OR" can't absorb entity IDs directly, so the entity IDs
        # must be ANDed with the user's OR block, not dropped.
        user_filter = {
            "OR": [{"categories": {"in": ["work"]}}, {"categories": {"in": ["personal"]}}]
        }
        backend = _make_backend()
        with patch.object(backend, "_request", return_value={"results": []}) as mock_request:
            backend.search(
                "invoices",
                user_id="alice",
                run_id="r1",
                filters=user_filter,
            )

        filters = mock_request.call_args.kwargs["json"]["filters"]
        assert filters == {"AND": [{"user_id": "alice"}, {"run_id": "r1"}, user_filter]}

    def test_filter_passthrough_unchanged_without_entity_ids(self):
        # Without entity IDs the pre-built filter is still passed through as-is.
        backend = _make_backend()
        with patch.object(backend, "_request", return_value={"results": []}) as mock_request:
            backend.search("q", filters={"AND": [{"user_id": "bob"}]})

        assert mock_request.call_args.kwargs["json"]["filters"] == {"AND": [{"user_id": "bob"}]}
