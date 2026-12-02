from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("anthropic", reason="anthropic package not installed")

from anthropic import Anthropic
from anthropic.types import Message, Usage

from mem0.configs.llms.anthropic import AnthropicConfig
from mem0.llms.anthropic import AnthropicLLM


@pytest.mark.parametrize("sampling", [{"temperature": 0.7}, {"temperature": None, "top_p": 0.9}])
def test_generate_response_accepts_the_installed_sdk(sampling):
    response = Message(
        id="msg-test",
        type="message",
        role="assistant",
        model="claude-sonnet-4-6",
        content=[{"type": "text", "text": "OK"}],
        stop_reason="end_turn",
        usage=Usage(input_tokens=1, output_tokens=1),
    )
    with Anthropic(api_key="test-key") as client:
        with patch.object(client.messages, "_post", return_value=response) as post:
            with patch("mem0.llms.anthropic.anthropic.Anthropic", return_value=client):
                llm = AnthropicLLM(AnthropicConfig(api_key="test-key", **sampling))
            assert llm.generate_response([{"role": "user", "content": "Hi"}]) == "OK"

    assert post.call_count == 1
    assert post.call_args.kwargs["body"]["messages"] == [{"role": "user", "content": "Hi"}]


@pytest.mark.parametrize("sampling", [{"temperature": 0.7}, {"temperature": None, "top_p": 0.9}])
def test_generate_response_keeps_sampling_for_legacy_sdk(sampling):
    sent = []

    def create(*, model, messages, system, max_tokens, temperature=None, top_p=None):
        sent.append({"temperature": temperature, "top_p": top_p})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="OK")])

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    with patch("mem0.llms.anthropic.anthropic.Anthropic", return_value=client):
        llm = AnthropicLLM(AnthropicConfig(api_key="test-key", **sampling))

    assert llm.generate_response([{"role": "user", "content": "Hi"}]) == "OK"
    assert sent == [{"temperature": sampling["temperature"], "top_p": sampling.get("top_p")}]


def test_generate_response_filters_sampling_kwargs_independently():
    sent = []

    def create(*, model, messages, system, max_tokens, top_p):
        sent.append(top_p)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="OK")])

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    with patch("mem0.llms.anthropic.anthropic.Anthropic", return_value=client):
        llm = AnthropicLLM(AnthropicConfig(api_key="test-key", temperature=None, top_p=0.9))

    assert llm.generate_response([{"role": "user", "content": "Hi"}], temperature=0.4) == "OK"
    assert sent == [0.9]


def test_generate_response_preserves_sampling_for_kwargs_client():
    sent = []

    def create(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="OK")])

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    with patch("mem0.llms.anthropic.anthropic.Anthropic", return_value=client):
        llm = AnthropicLLM(AnthropicConfig(api_key="test-key", temperature=0.7))

    assert llm.generate_response([{"role": "user", "content": "Hi"}]) == "OK"
    assert sent[0]["temperature"] == 0.7
