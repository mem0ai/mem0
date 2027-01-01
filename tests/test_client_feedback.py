from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mem0.client.main import AsyncMemoryClient, MemoryClient


def _build_memory_client(response_payload=None):
    client = MemoryClient.__new__(MemoryClient)
    client.user_email = "user@example.com"
    client.client = MagicMock()
    response = client.client.post.return_value
    response.json.return_value = response_payload or {"message": "Feedback recorded"}
    response.raise_for_status.return_value = None
    return client


def test_memory_client_feedback_uses_single_telemetry_payload():
    client = _build_memory_client()

    with patch("mem0.client.main.capture_client_event") as mock_capture:
        result = client.feedback("mem_1", feedback="positive", feedback_reason="accurate")

    assert result == {"message": "Feedback recorded"}
    client.client.post.assert_called_once_with(
        "/v1/feedback/",
        json={"memory_id": "mem_1", "feedback": "POSITIVE", "feedback_reason": "accurate"},
    )
    mock_capture.assert_called_once_with(
        "client.feedback",
        client,
        {"feedback": "POSITIVE", "has_feedback_reason": True, "sync_type": "sync"},
    )


@pytest.mark.asyncio
async def test_async_memory_client_feedback_uses_single_telemetry_payload():
    client = AsyncMemoryClient.__new__(AsyncMemoryClient)
    client.user_email = "user@example.com"
    client.async_client = MagicMock()

    response = MagicMock()
    response.json.return_value = {"message": "Feedback recorded"}
    response.raise_for_status.return_value = None
    client.async_client.post = AsyncMock(return_value=response)

    with patch("mem0.client.main.capture_client_event") as mock_capture:
        result = await client.feedback("mem_1", feedback="negative", feedback_reason="outdated")

    assert result == {"message": "Feedback recorded"}
    client.async_client.post.assert_awaited_once_with(
        "/v1/feedback/",
        json={"memory_id": "mem_1", "feedback": "NEGATIVE", "feedback_reason": "outdated"},
    )
    mock_capture.assert_called_once_with(
        "client.feedback",
        client,
        {"feedback": "NEGATIVE", "has_feedback_reason": True, "sync_type": "async"},
    )


def test_update_project_telemetry_sends_keys_only():
    client = _build_memory_client({"message": "Updated"})
    client.org_id = "org1"
    client.project_id = "proj1"
    client.client.patch.return_value = MagicMock(
        json=lambda: {"message": "Updated"},
        raise_for_status=lambda: None,
    )
    client._validate_org_project = MagicMock()
    client._prepare_params = MagicMock(return_value={"org_id": "org1", "project_id": "proj1"})

    with patch("mem0.client.main.capture_client_event") as mock_capture:
        client.update_project(custom_instructions="secret prompt", custom_categories=[{"name": "work"}])

    mock_capture.assert_called_once_with(
        "client.update_project",
        client,
        {"keys": ["custom_instructions", "custom_categories"], "sync_type": "sync"},
    )


@pytest.mark.asyncio
async def test_async_update_project_telemetry_sends_keys_only():
    client = AsyncMemoryClient.__new__(AsyncMemoryClient)
    client.user_email = "user@example.com"
    client.org_id = "org1"
    client.project_id = "proj1"
    client.async_client = MagicMock()
    response = MagicMock()
    response.json.return_value = {"message": "Updated"}
    response.raise_for_status.return_value = None
    client.async_client.patch = AsyncMock(return_value=response)
    client._validate_org_project = MagicMock()
    client._prepare_params = MagicMock(return_value={"org_id": "org1", "project_id": "proj1"})

    with patch("mem0.client.main.capture_client_event") as mock_capture:
        await client.update_project(custom_instructions="secret prompt")

    mock_capture.assert_called_once_with(
        "client.update_project",
        client,
        {"keys": ["custom_instructions"], "sync_type": "async"},
    )


def test_server_main_loads_dotenv_before_telemetry_import():
    import ast
    from pathlib import Path

    server_main = Path(__file__).resolve().parents[1] / "server" / "main.py"
    tree = ast.parse(server_main.read_text(encoding="utf-8"))

    load_dotenv_line = None
    telemetry_import_line = None
    for node in tree.body:
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "load_dotenv"
            and load_dotenv_line is None
        ):
            load_dotenv_line = node.lineno
        if isinstance(node, ast.Import) and any(alias.name == "telemetry" for alias in node.names):
            telemetry_import_line = node.lineno

    assert load_dotenv_line is not None
    assert telemetry_import_line is not None
    assert load_dotenv_line < telemetry_import_line
