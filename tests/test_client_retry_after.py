from datetime import datetime, timezone

import httpx
import pytest

import mem0.client.utils as client_utils
from mem0.client.utils import api_error_handler
from mem0.exceptions import RateLimitError


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 3, 0, 0, 0, 250000, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("header", "expected_delay"),
    [
        ("Thu, 03 Dec 2026 00:02:00 GMT", 120),
        ("Thursday, 03-Dec-26 00:02:00 GMT", 120),
        ("Thu Dec  3 00:02:00 2026", 120),
        ("Thu, 03 Dec 2026 00:00:00 GMT", 0),
        ("120", 120),
        ("not a date", None),
        (None, None),
    ],
)
@pytest.mark.asyncio
@pytest.mark.parametrize("is_async", [False, True])
async def test_rate_limit_preserves_retry_after_delay(monkeypatch, header, expected_delay, is_async):
    monkeypatch.setattr(client_utils, "datetime", FrozenDateTime, raising=False)

    def respond(request):
        headers = {"X-RateLimit-Remaining": "0"}
        if header is not None:
            headers["Retry-After"] = header
        return httpx.Response(429, json={"detail": "Try again later"}, headers=headers)

    transport = httpx.MockTransport(respond)

    @api_error_handler
    def request_sync():
        with httpx.Client(transport=transport) as client:
            client.get("https://example.test/memories").raise_for_status()

    @api_error_handler
    async def request_async():
        async with httpx.AsyncClient(transport=transport) as client:
            (await client.get("https://example.test/memories")).raise_for_status()

    with pytest.raises(RateLimitError) as raised:
        if is_async:
            await request_async()
        else:
            request_sync()

    assert raised.value.error_code == "HTTP_429"
    assert raised.value.debug_info["x_ratelimit_remaining"] == "0"
    if expected_delay is None:
        assert "retry_after" not in raised.value.debug_info
    else:
        assert raised.value.debug_info["retry_after"] == expected_delay
