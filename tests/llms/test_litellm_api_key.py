from unittest.mock import patch

import litellm
import openai._base_client as base_client
import pytest
from litellm.llms.openai.openai import OpenAIChatCompletion
from openai import DefaultHttpxClient

from mem0.configs.llms.base import BaseLlmConfig
from mem0.llms.litellm import LiteLLM


@pytest.mark.parametrize(
    ("configured_key", "environment_key", "expected_key"),
    [
        ("configured-key", None, "configured-key"),
        ("configured-key", "environment-key", "configured-key"),
        (None, "environment-key", "environment-key"),
        ("", "environment-key", "environment-key"),
        (None, None, None),
    ],
)
def test_configured_key_reaches_actual_sdk_request(monkeypatch, configured_key, environment_key, expected_key):
    monkeypatch.setattr(litellm, "telemetry", False)
    monkeypatch.setattr(litellm, "api_key", None)
    monkeypatch.setattr(litellm, "openai_key", None)
    monkeypatch.setattr(litellm, "suppress_debug_info", True)
    if environment_key is None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENAI_API_KEY", environment_key)
    requests = []
    sdk_httpx = getattr(base_client, "httpx2", None) or base_client.httpx

    def respond(request):
        requests.append(request)
        return sdk_httpx.Response(
            200,
            json={
                "id": "chat-test",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-4.1",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    llm = LiteLLM(BaseLlmConfig(model="openai/gpt-4.1", api_key=configured_key))
    with DefaultHttpxClient(transport=sdk_httpx.MockTransport(respond)) as client:
        with (
            patch.object(OpenAIChatCompletion, "_get_sync_http_client", return_value=client),
            patch.object(OpenAIChatCompletion, "get_cached_openai_client", return_value=None),
            patch.object(OpenAIChatCompletion, "set_cached_openai_client"),
        ):
            if expected_key is None:
                with pytest.raises((litellm.AuthenticationError, litellm.InternalServerError)):
                    llm.generate_response([{"role": "user", "content": "Hi"}])
                assert requests == []
            else:
                assert llm.generate_response([{"role": "user", "content": "Hi"}]) == "OK"

    if expected_key is not None:
        assert len(requests) == 1
        assert requests[0].headers["Authorization"] == f"Bearer {expected_key}"


def test_configured_key_is_forwarded_with_tools(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    llm = LiteLLM(BaseLlmConfig(model="openai/gpt-4.1", api_key="configured-key"))
    response = litellm.ModelResponse(choices=[{"message": {"role": "assistant", "content": "OK"}}])
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

    with patch("mem0.llms.litellm.litellm.completion", return_value=response) as completion:
        result = llm.generate_response([{"role": "user", "content": "Hi"}], tools=tools)

    assert result == {"content": "OK", "tool_calls": []}
    assert completion.call_args.kwargs["api_key"] == "configured-key"
