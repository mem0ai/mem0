"""Tests for ``mem0.client.project.Project.update`` — focused on the
parameter-passthrough surface.

Verifies the kwarg → JSON payload mapping for every supported field
(``custom_instructions``, ``custom_categories``, ``multilingual``,
``decay``, ``agent_custom_instructions``), the ValueError when no field
is provided, and the URL/method shape. The HTTP layer is mocked.
"""

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def project():
    """Build a ``Project`` with a mocked httpx client.

    Bypasses ``MemoryClient`` so the test stays focused on
    ``Project.update`` payload construction.
    """
    http = MagicMock()
    http.patch.return_value = MagicMock(
        json=lambda: {"message": "Updated"},
        raise_for_status=lambda: None,
    )
    with patch("mem0.client.project.capture_client_event"):
        from mem0.client.project import Project

        proj = Project(client=http, org_id="org1", project_id="proj1")
        yield proj, http


def _patch_payload(http):
    """Return the JSON body sent on the last PATCH, stripped of the SDK's
    standard auth params (``org_id``, ``project_id``) that ``_prepare_params``
    injects on every request."""
    assert http.patch.called, "expected a PATCH call"
    _, kwargs = http.patch.call_args
    body = dict(kwargs.get("json", {}))
    body.pop("org_id", None)
    body.pop("project_id", None)
    return body


class TestProjectUpdateDecay:
    def test_decay_true_sent_in_payload(self, project):
        proj, http = project
        proj.update(decay=True)
        assert _patch_payload(http) == {"decay": True}

    def test_decay_false_sent_in_payload(self, project):
        """Explicit ``False`` must round-trip — not be filtered as falsy."""
        proj, http = project
        proj.update(decay=False)
        assert _patch_payload(http) == {"decay": False}

    def test_decay_combined_with_multilingual(self, project):
        proj, http = project
        proj.update(multilingual=True, decay=True)
        assert _patch_payload(http) == {
            "multilingual": True,
            "decay": True,
        }

    def test_decay_omitted_when_none(self, project):
        """When the caller doesn't pass ``decay``, it must not appear in
        the payload — backwards compatible with pre-decay callers."""
        proj, http = project
        proj.update(multilingual=False)
        payload = _patch_payload(http)
        assert payload == {"multilingual": False}
        assert "decay" not in payload

    def test_no_args_raises_with_decay_in_message(self, project):
        proj, _ = project
        with pytest.raises(ValueError, match=r"decay"):
            proj.update()

    def test_url_targets_project_endpoint(self, project):
        proj, http = project
        proj.update(decay=True)
        args, _ = http.patch.call_args
        assert args[0] == "/api/v1/orgs/organizations/org1/projects/proj1/"


class TestProjectUpdateAgentCustomInstructions:
    def test_agent_custom_instructions_sent_in_payload(self, project):
        proj, http = project
        proj.update(agent_custom_instructions="remember tool failures")
        assert _patch_payload(http) == {"agent_custom_instructions": "remember tool failures"}

    def test_agent_custom_instructions_alone_satisfies_the_guard(self, project):
        """It is a standalone field, so setting only it must not raise."""
        proj, http = project
        proj.update(agent_custom_instructions="remember tool failures")
        assert http.patch.called

    def test_empty_string_round_trips_to_clear_the_field(self, project):
        """An empty string must survive the ``is not None`` filter, not be dropped as falsy."""
        proj, http = project
        proj.update(agent_custom_instructions="")
        assert _patch_payload(http) == {"agent_custom_instructions": ""}

    def test_combined_with_custom_instructions(self, project):
        """Both sets in one PATCH: the split-instruction configuration."""
        proj, http = project
        proj.update(
            custom_instructions="remember user preferences",
            agent_custom_instructions="remember tool failures",
        )
        assert _patch_payload(http) == {
            "custom_instructions": "remember user preferences",
            "agent_custom_instructions": "remember tool failures",
        }

    def test_omitted_when_none(self, project):
        """Callers that don't pass it must send an unchanged payload."""
        proj, http = project
        proj.update(custom_instructions="be concise")
        payload = _patch_payload(http)
        assert payload == {"custom_instructions": "be concise"}
        assert "agent_custom_instructions" not in payload

    def test_no_args_raises_with_agent_instructions_in_message(self, project):
        proj, _ = project
        with pytest.raises(ValueError, match=r"agent_custom_instructions"):
            proj.update()


class TestProjectUpdateBackwardsCompat:
    def test_multilingual_only_still_works(self, project):
        """Pre-decay callers (multilingual only) keep working unchanged."""
        proj, http = project
        proj.update(multilingual=True)
        assert _patch_payload(http) == {"multilingual": True}

    def test_custom_instructions_only_still_works(self, project):
        proj, http = project
        proj.update(custom_instructions="be concise")
        assert _patch_payload(http) == {"custom_instructions": "be concise"}


class TestProjectTelemetryRedaction:
    def test_update_does_not_leak_raw_instructions_or_categories(self):
        from mem0.client.project import Project

        http = MagicMock()
        http.patch.return_value = MagicMock(
            json=lambda: {"message": "Updated"},
            raise_for_status=lambda: None,
        )
        with patch("mem0.client.project.capture_client_event") as mock_capture:
            proj = Project(client=http, org_id="org1", project_id="proj1")
            proj.update(
                custom_instructions="secret prompt",
                custom_categories=[{"cat": "private"}],
                agent_custom_instructions="secret agent prompt",
                multilingual=True,
                decay={"days": 7},
            )

        _, _, payload = mock_capture.call_args[0]
        assert payload == {
            "has_custom_instructions": True,
            "has_custom_categories": True,
            "multilingual": True,
            "has_decay": True,
            "has_agent_custom_instructions": True,
            "sync_type": "sync",
        }
        assert "secret prompt" not in str(payload)
        assert "secret agent prompt" not in str(payload)

    def test_add_and_update_member_omit_email_from_telemetry(self):
        from mem0.client.project import Project

        http = MagicMock()
        http.post.return_value = MagicMock(json=lambda: {"ok": True}, raise_for_status=lambda: None)
        http.put.return_value = MagicMock(json=lambda: {"ok": True}, raise_for_status=lambda: None)
        with patch("mem0.client.project.capture_client_event") as mock_capture:
            proj = Project(client=http, org_id="org1", project_id="proj1")
            proj.add_member(email="alice@example.com", role="OWNER")
            proj.update_member(email="alice@example.com", role="READER")

        assert mock_capture.call_count == 2
        assert mock_capture.call_args_list[0][0][2] == {"role": "OWNER", "sync_type": "sync"}
        assert mock_capture.call_args_list[1][0][2] == {"role": "READER", "sync_type": "sync"}

    @pytest.mark.asyncio
    async def test_async_project_omits_pii_and_raw_prompts(self):
        from unittest.mock import AsyncMock
        from mem0.client.project import AsyncProject

        http = MagicMock()
        ok_resp = MagicMock(json=lambda: {"ok": True}, raise_for_status=lambda: None)
        http.patch = AsyncMock(return_value=ok_resp)
        http.post = AsyncMock(return_value=ok_resp)
        http.put = AsyncMock(return_value=ok_resp)

        with patch("mem0.client.project.capture_client_event") as mock_capture:
            proj = AsyncProject(client=http, org_id="org1", project_id="proj1")
            await proj.update(custom_instructions="secret", agent_custom_instructions="agent secret")
            await proj.add_member(email="bob@example.com", role="READER")
            await proj.update_member(email="bob@example.com", role="OWNER")

        assert mock_capture.call_args_list[0][0][2] == {
            "has_custom_instructions": True,
            "has_custom_categories": False,
            "multilingual": None,
            "has_decay": False,
            "has_agent_custom_instructions": True,
            "sync_type": "async",
        }
        assert mock_capture.call_args_list[1][0][2] == {"role": "READER", "sync_type": "async"}
        assert mock_capture.call_args_list[2][0][2] == {"role": "OWNER", "sync_type": "async"}
