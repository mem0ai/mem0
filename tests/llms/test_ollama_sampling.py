from unittest.mock import patch

import pytest

pytest.importorskip("ollama", reason="ollama package not installed")

from ollama import ChatResponse, Client

from mem0.configs.llms.ollama import OllamaConfig
from mem0.llms.ollama import OllamaLLM


@pytest.mark.parametrize(
    ("config_kwargs", "call_kwargs", "expected_top_k"),
    [
        ({}, {}, 1),
        ({"top_k": 42}, {}, 42),
        ({"top_k": 0}, {}, 0),
        ({"top_k": None}, {}, None),
        ({"top_k": 42}, {"response_format": {"type": "json_object"}}, 42),
        (
            {"top_k": 42},
            {"tools": [{"type": "function", "function": {"name": "noop", "parameters": {"type": "object"}}}]},
            42,
        ),
        ({"model": "deepseek-r1", "top_k": 42}, {}, 42),
    ],
    ids=["default", "explicit", "zero", "unset", "json", "tools", "reasoning-model"],
)
def test_generate_response_forwards_top_k_to_ollama(config_kwargs, call_kwargs, expected_top_k):
    config = OllamaConfig(**{"model": "llama3.1:70b", **config_kwargs})
    client = Client()
    response = ChatResponse(message={"role": "assistant", "content": "OK"})

    with patch.object(client, "_request", return_value=response) as request:
        with patch("mem0.llms.ollama.Client", return_value=client):
            llm = OllamaLLM(config)
        result = llm.generate_response([{"role": "user", "content": "Hi"}], **call_kwargs)

    assert result == ({"content": "OK", "tool_calls": []} if call_kwargs.get("tools") else "OK")
    assert request.call_count == 1
    body = request.call_args.kwargs["json"]
    assert body["model"] == config.model
    if expected_top_k is None:
        assert "top_k" not in body["options"]
    else:
        assert body["options"]["top_k"] == expected_top_k
