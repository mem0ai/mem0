from unittest.mock import Mock, patch

import pytest

from mem0.configs.llms.base import BaseLlmConfig
from mem0.llms import litellm


def _mock_completion(response):
    mock_litellm = Mock()
    mock_litellm.supports_function_calling.return_value = True
    mock_litellm.completion.return_value = response
    return mock_litellm


def _response(content="OK"):
    response = Mock()
    response.choices = [Mock(message=Mock(content=content))]
    return response


def test_configured_api_key_is_forwarded():
    config = BaseLlmConfig(model="openai/gpt-4.1", api_key="configured-key")
    llm = litellm.LiteLLM(config)
    messages = [{"role": "user", "content": "Hi"}]

    with patch("mem0.llms.litellm.litellm", _mock_completion(_response())) as mock_litellm:
        assert llm.generate_response(messages) == "OK"

    _, kwargs = mock_litellm.completion.call_args
    assert kwargs["api_key"] == "configured-key"


@pytest.mark.parametrize("api_key", [None, ""])
def test_omitted_or_empty_api_key_is_left_to_litellm(api_key):
    config = BaseLlmConfig(model="openai/gpt-4.1", api_key=api_key)
    llm = litellm.LiteLLM(config)
    messages = [{"role": "user", "content": "Hi"}]

    with patch("mem0.llms.litellm.litellm", _mock_completion(_response())) as mock_litellm:
        assert llm.generate_response(messages) == "OK"

    _, kwargs = mock_litellm.completion.call_args
    assert "api_key" not in kwargs


def test_configured_api_key_is_forwarded_with_tools():
    config = BaseLlmConfig(model="openai/gpt-4.1", api_key="configured-key")
    llm = litellm.LiteLLM(config)
    messages = [{"role": "user", "content": "Hi"}]
    tools = [{"type": "function", "function": {"name": "test", "parameters": {}}}]

    response = _response()
    response.choices[0].message.tool_calls = None
    with patch("mem0.llms.litellm.litellm", _mock_completion(response)) as mock_litellm:
        llm.generate_response(messages, tools=tools)

    _, kwargs = mock_litellm.completion.call_args
    assert kwargs["api_key"] == "configured-key"
