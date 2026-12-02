import json

import httpx
import pytest

from mem0 import AsyncMemoryClient, MemoryClient
from mem0.exceptions import ValidationError


@pytest.mark.parametrize(
    ("content_type", "body", "is_json"),
    [
        ("application/json", None, True),
        ("Application/JSON", None, True),
        ("application/problem+json", None, True),
        ("application/vnd.mem0.error+json; charset=utf-8", None, True),
        ("Application/Problem+Json; Charset=UTF-8", None, True),
        ("text/plain", None, False),
        ("application/json", "not JSON", False),
    ],
)
@pytest.mark.asyncio
@pytest.mark.parametrize("is_async", [False, True])
async def test_search_preserves_json_error_details(monkeypatch, content_type, body, is_json, is_async):
    def validate_api_key(client):
        client.org_id = "test-org"
        client.project_id = "test-project"
        return None

    monkeypatch.setattr(MemoryClient, "_validate_api_key", validate_api_key)
    monkeypatch.setattr(AsyncMemoryClient, "_validate_api_key", validate_api_key)
    monkeypatch.setattr("mem0.client.main.capture_client_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("mem0.client.main._maybe_alias_anon_to_email", lambda *args: None)
    payload = {"detail": "Invalid filter value", "errors": [{"field": "filters", "code": "invalid"}]}
    raw_body = body if body is not None else json.dumps(payload)

    def respond(request):
        assert request.method == "POST"
        assert request.url.path == "/v3/memories/search/"
        return httpx.Response(400, content=raw_body, headers={"Content-Type": content_type})

    transport = httpx.MockTransport(respond)

    with pytest.raises(ValidationError) as raised:
        if is_async:
            async with httpx.AsyncClient(transport=transport) as http_client:
                client = AsyncMemoryClient(api_key="test-key", host="https://example.test", client=http_client)
                await client.search("food", filters={"user_id": "alice"})
        else:
            with httpx.Client(transport=transport) as http_client:
                client = MemoryClient(api_key="test-key", host="https://example.test", client=http_client)
                client.search("food", filters={"user_id": "alice"})

    assert raised.value.message == (payload["detail"] if is_json else raw_body)
    assert raised.value.details == (payload if is_json else {})
    assert raised.value.error_code == "HTTP_400"
    assert raised.value.debug_info["status_code"] == 400
