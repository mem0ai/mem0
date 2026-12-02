import copy
from unittest.mock import patch

import pytest

pytest.importorskip("anthropic", reason="anthropic package not installed")

from anthropic import Anthropic
from anthropic.types import Message, Usage

from mem0.configs.llms.anthropic import AnthropicConfig
from mem0.llms.anthropic import AnthropicLLM


@pytest.mark.parametrize(
    ("system_contents", "expected_system"),
    [
        ([], ""),
        (["Extract food preferences."], "Extract food preferences."),
        ([""], ""),
        (
            [[{"type": "text", "text": "Extract food preferences.", "cache_control": {"type": "ephemeral"}}]],
            [{"type": "text", "text": "Extract food preferences.", "cache_control": {"type": "ephemeral"}}],
        ),
        (
            ["Extract food preferences.", "Return a JSON object."],
            [
                {"type": "text", "text": "Extract food preferences."},
                {"type": "text", "text": "Return a JSON object."},
            ],
        ),
        (
            [[{"type": "text", "text": "Extract food preferences."}], "Return a JSON object."],
            [
                {"type": "text", "text": "Extract food preferences."},
                {"type": "text", "text": "Return a JSON object."},
            ],
        ),
        (
            ["Extract food preferences.", [{"type": "text", "text": "Return a JSON object."}]],
            [
                {"type": "text", "text": "Extract food preferences."},
                {"type": "text", "text": "Return a JSON object."},
            ],
        ),
        (
            [
                [{"type": "text", "text": "Extract food preferences.", "cache_control": {"type": "ephemeral"}}],
                [{"type": "text", "text": "Return a JSON object."}],
            ],
            [
                {"type": "text", "text": "Extract food preferences.", "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "Return a JSON object."},
            ],
        ),
        (["", "Return a JSON object."], [{"type": "text", "text": "Return a JSON object."}]),
        (["Extract food preferences.", ""], [{"type": "text", "text": "Extract food preferences."}]),
        (["", ""], ""),
    ],
    ids=[
        "none",
        "single-string",
        "single-empty-string",
        "single-block-list",
        "strings",
        "blocks-string",
        "string-blocks",
        "block-lists",
        "leading-empty-string",
        "trailing-empty-string",
        "empty-strings",
    ],
)
def test_generate_response_preserves_system_messages(system_contents, expected_system):
    turns = [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "I like apples."},
    ]
    messages = turns[:1] + [{"role": "system", "content": content} for content in system_contents] + turns[1:]
    original_messages = copy.deepcopy(messages)

    response = Message(
        id="msg-test",
        type="message",
        role="assistant",
        model="claude-sonnet-4-6",
        content=[{"type": "text", "text": '{"facts": []}'}],
        stop_reason="end_turn",
        usage=Usage(input_tokens=1, output_tokens=1),
    )
    with Anthropic(api_key="test-key") as client:
        with patch.object(client.messages, "_post", return_value=response) as post:
            with patch("mem0.llms.anthropic.anthropic.Anthropic", return_value=client):
                llm = AnthropicLLM(
                    AnthropicConfig(api_key="test-key", model="claude-sonnet-4-6", enable_sampling_parameters=False)
                )
            assert llm.generate_response(messages) == '{"facts": []}'

    assert post.call_count == 1
    assert post.call_args.kwargs["body"]["system"] == expected_system
    assert post.call_args.kwargs["body"]["messages"] == turns
    assert messages == original_messages
