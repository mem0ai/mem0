"""Tests for chatty LLM JSON parsing robustness.

Validates that extract_json and the full fallback chain correctly handle
responses from local LLMs (LM Studio, Ollama) that wrap JSON in
conversational text, markdown code blocks, or both.
"""

import json
from unittest.mock import Mock

import pytest

from mem0.memory.utils import (
    content_with_reasoning_fallback,
    extract_final_json,
    extract_json,
    remove_code_blocks,
)

# --- Test extract_json ---

class TestExtractJson:
    """Tests for extract_json utility."""

    def test_pure_json(self):
        text = '{"memory": [{"id": "0", "text": "likes basketball", "event": "ADD"}]}'
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "likes basketball"

    def test_json_in_markdown_code_block(self):
        text = '```json\n{"memory": [{"id": "0", "text": "likes basketball", "event": "ADD"}]}\n```'
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "likes basketball"

    def test_json_in_plain_code_block(self):
        text = '```\n{"memory": [{"id": "0", "text": "likes basketball", "event": "ADD"}]}\n```'
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "likes basketball"

    def test_chatty_with_markdown(self):
        """extract_json can handle embedded code blocks via re.search."""
        text = """Here is the extracted memory:
```json
{"memory": [{"id": "0", "text": "likes basketball", "event": "ADD"}]}
```
I hope this helps!"""
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "likes basketball"

    def test_chatty_without_markdown(self):
        """extract_json finds JSON by {/} boundaries when no code block is present."""
        text = """Here is the memory update you requested:
{"memory": [{"id": "0", "text": "likes gaming", "event": "ADD"}]}
That's the result."""
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "likes gaming"

    def test_chatty_multiline_json_without_markdown(self):
        """extract_json finds multi-line JSON by {/} boundaries."""
        text = """Here is the memory update:
{
  "memory": [
    {
      "id": "0",
      "text": "User likes gaming",
      "event": "ADD"
    }
  ]
}
"""
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["text"] == "User likes gaming"

    def test_no_json_at_all(self):
        """No JSON in the text — should return as-is."""
        text = "I don't have any memory updates."
        result = extract_json(text)
        assert result == text

    def test_whitespace_padding(self):
        text = '  \n  {"memory": []}  \n  '
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed == {"memory": []}

    def test_nested_json_objects(self):
        """JSON with nested objects should find outermost braces."""
        text = 'Sure! {"memory": [{"id": "0", "text": "test", "event": "ADD"}]} Done.'
        result = extract_json(text)
        parsed = json.loads(result)
        assert parsed["memory"][0]["id"] == "0"


# --- Test remove_code_blocks ---

class TestRemoveCodeBlocks:
    """Tests for remove_code_blocks — verify it does NOT handle chatty text."""

    def test_clean_code_block(self):
        text = '```json\n{"memory": []}\n```'
        result = remove_code_blocks(text)
        parsed = json.loads(result)
        assert parsed == {"memory": []}

    def test_no_code_block(self):
        """Without code blocks, returns content as-is (may not be valid JSON)."""
        text = 'Here is the result: {"memory": []}'
        result = remove_code_blocks(text)
        # This should NOT be parseable as JSON because it has leading text
        with pytest.raises(json.JSONDecodeError):
            json.loads(result)

    def test_think_tags_removed_inside_code_block(self):
        """Think tags inside a code block response are removed."""
        text = '```json\n<think>reasoning here</think>\n{"memory": []}\n```'
        result = remove_code_blocks(text)
        parsed = json.loads(result)
        assert parsed == {"memory": []}

    def test_think_tags_before_code_block_not_handled(self):
        """Think tags before code block cause regex to miss — fallback needed.

        This is a known limitation of remove_code_blocks: it matches the code
        block regex first, and only strips think tags from the result. When
        think tags come before the code block, the regex fails entirely.
        The fallback chain (extract_json) handles this case.
        """
        text = '<think>reasoning here</think>\n```json\n{"memory": []}\n```'
        result = remove_code_blocks(text)
        with pytest.raises(json.JSONDecodeError):
            json.loads(result)


# --- Test the full fallback chain (remove_code_blocks -> extract_json) ---

class TestFallbackChain:
    """Tests the actual fallback pattern used in _add_to_vector_store:
    try json.loads(remove_code_blocks(response))
    except JSONDecodeError: json.loads(extract_json(response))
    """

    def _parse_with_fallback(self, response):
        """Mimics the parsing logic in _add_to_vector_store."""
        try:
            return json.loads(remove_code_blocks(response), strict=False)
        except json.JSONDecodeError:
            extracted = extract_json(response)
            return json.loads(extracted, strict=False)

    def test_clean_json(self):
        response = '{"memory": [{"id": "0", "text": "Name is Alex", "event": "ADD"}]}'
        result = self._parse_with_fallback(response)
        assert result["memory"][0]["text"] == "Name is Alex"

    def test_markdown_wrapped(self):
        response = '```json\n{"memory": [{"id": "0", "text": "Name is Alex", "event": "ADD"}]}\n```'
        result = self._parse_with_fallback(response)
        assert result["memory"][0]["text"] == "Name is Alex"

    def test_chatty_markdown(self):
        """Issue #3788: LLM wraps in conversational text + markdown."""
        response = """Here is the extracted memory:
```json
{
  "memory": [
    {"id": "0", "text": "Name is Alex", "event": "ADD"},
    {"id": "1", "text": "Love basketball", "event": "ADD"},
    {"id": "2", "text": "Love gaming", "event": "ADD"}
  ]
}
```
I hope this helps!"""
        result = self._parse_with_fallback(response)
        assert len(result["memory"]) == 3
        assert result["memory"][0]["text"] == "Name is Alex"
        assert result["memory"][1]["text"] == "Love basketball"
        assert result["memory"][2]["text"] == "Love gaming"

    def test_chatty_no_markdown(self):
        """Issue #3788: LLM wraps in conversational text without markdown."""
        response = """Here is the memory update you requested:
{
  "memory": [
    {"id": "0", "text": "Name is Alex", "event": "ADD"},
    {"id": "1", "text": "Love basketball", "event": "ADD"}
  ]
}"""
        result = self._parse_with_fallback(response)
        assert len(result["memory"]) == 2

    def test_think_tags_with_json(self):
        """Reasoning model with <think> tags."""
        response = '<think>Let me process this...</think>\n```json\n{"memory": [{"id": "0", "text": "test", "event": "ADD"}]}\n```'
        result = self._parse_with_fallback(response)
        assert result["memory"][0]["text"] == "test"

    def test_lmstudio_style_response(self):
        """Mimics the actual LM Studio response format from the issue."""
        response = """{
  "memory": [
    {
      "id": "0",
      "text": "Name is Alex",
      "event": "ADD"
    },
    {
      "id": "1",
      "text": "Love basketball",
      "event": "ADD"
    },
    {
      "id": "2",
      "text": "Love gaming",
      "event": "ADD"
    }
  ]
}"""
        result = self._parse_with_fallback(response)
        assert len(result["memory"]) == 3

    def test_completely_invalid_response(self):
        """If both attempts fail, the outer except in main.py catches it."""
        response = "I don't understand the question"
        with pytest.raises(json.JSONDecodeError):
            self._parse_with_fallback(response)

    def test_facts_extraction_fallback(self):
        """Also verify the pattern works for facts extraction responses."""
        response = 'Sure! Here are the facts:\n{"facts": ["Name is Alex", "Loves basketball"]}\nHope that helps!'
        result = self._parse_with_fallback(response)
        assert result["facts"] == ["Name is Alex", "Loves basketball"]


def _reasoning_msg(content="", reasoning_content=None, reasoning=None):
    """Build a message mock with explicit reasoning fields (a bare ``Mock`` auto-creates truthy
    attributes that would defeat the ``isinstance(str)`` guard under test)."""
    message = Mock()
    message.content = content
    message.reasoning_content = reasoning_content
    message.reasoning = reasoning
    return message


class TestExtractFinalJson:
    """JSON recovery from reasoning text via json.JSONDecoder().raw_decode."""

    def test_trailing_json_after_prose(self):
        assert json.loads(extract_final_json('reasoning...\n{"a": 1}')) == {"a": 1}

    def test_nested_objects_returns_outer(self):
        assert json.loads(extract_final_json('{"a": {"b": 2}}')) == {"a": {"b": 2}}

    def test_last_valid_object_wins(self):
        assert json.loads(extract_final_json('{"first": 1} {"second": 2}')) == {"second": 2}

    def test_trailing_stray_brace_falls_back(self):
        assert json.loads(extract_final_json('{"a": 1} note }')) == {"a": 1}

    def test_invalid_later_object_falls_back_to_earlier(self):
        assert json.loads(extract_final_json('{"a": 1} use {curly braces}')) == {"a": 1}

    def test_fenced_json_recovered(self):
        assert json.loads(extract_final_json('answer:\n```json\n{"a": 1}\n```')) == {"a": 1}

    def test_think_block_braces_ignored(self):
        assert json.loads(extract_final_json('<think>{"wrong": 1}</think>{"right": 2}')) == {"right": 2}

    def test_think_only_returns_none(self):
        assert extract_final_json('<think>{"x": 1}</think>') is None

    def test_no_json_returns_none(self):
        assert extract_final_json("just prose, no json") is None

    def test_empty_returns_none(self):
        assert extract_final_json("") is None

    def test_brace_inside_string_value(self):
        # A brace inside a string must not break matching.
        text = '{"memory": ["User prefers placing { on a new line"]}'
        assert json.loads(extract_final_json(text)) == {"memory": ["User prefers placing { on a new line"]}

    def test_brace_and_quote_inside_string(self):
        text = r'note {"memory": ["weird }{ \" chars"]} end'
        assert json.loads(extract_final_json(text)) == {"memory": ['weird }{ " chars']}

    def test_control_char_in_string(self):
        # strict=False matches main.py's json.loads(..., strict=False): a raw newline in a string is tolerated.
        assert json.loads(extract_final_json('{"memory": ["line1\nline2"]}'), strict=False) == {
            "memory": ["line1\nline2"]
        }

    def test_truncated_json_returns_none(self):
        assert extract_final_json('reasoning {"memory": [{"id": "0", "text": "cut off') is None

    def test_top_level_array_returns_none(self):
        # The downstream consumer calls .get("memory"), so only objects are useful.
        assert extract_final_json("answer: [1, 2, 3]") is None


class TestContentWithReasoningFallback:
    """Empty-content reasoning-field recovery, gated on a JSON response_format."""

    JSON = {"type": "json_object"}

    def test_recovers_json_from_reasoning_content(self):
        message = _reasoning_msg(content="", reasoning_content='think...\n{"memory": []}')
        assert json.loads(content_with_reasoning_fallback(message, self.JSON)) == {"memory": []}

    def test_recovers_json_from_reasoning_field(self):
        # vLLM/Groq/gpt-oss/OpenRouter use ``reasoning`` rather than ``reasoning_content``.
        message = _reasoning_msg(content="", reasoning='cot...\n{"r": 2}')
        assert json.loads(content_with_reasoning_fallback(message, self.JSON)) == {"r": 2}

    def test_recovers_with_json_schema_format(self):
        # Structured output (json_schema) is also a JSON request.
        message = _reasoning_msg(content="", reasoning_content='{"s": 3}')
        assert json.loads(content_with_reasoning_fallback(message, {"type": "json_schema"})) == {"s": 3}

    def test_nonempty_content_skips_fallback(self):
        message = _reasoning_msg(content="real answer", reasoning_content='{"other": "json"}')
        assert content_with_reasoning_fallback(message, self.JSON) == "real answer"

    def test_no_valid_json_returns_original_content(self):
        message = _reasoning_msg(content="", reasoning_content="just prose, no json")
        assert content_with_reasoning_fallback(message, self.JSON) == ""

    def test_non_string_reasoning_field_skipped(self):
        # OpenRouter's ``reasoning`` can be an object; the string guard skips it without crashing.
        message = _reasoning_msg(content="", reasoning_content={"obj": 1})
        assert content_with_reasoning_fallback(message, self.JSON) == ""

    def test_gate_closed_without_response_format(self):
        # No response_format: an incidental JSON object in reasoning must not be injected.
        message = _reasoning_msg(content="", reasoning_content='chain of thought... {"stray": 1}')
        assert content_with_reasoning_fallback(message) == ""

    def test_gate_closed_for_non_json_response_format(self):
        message = _reasoning_msg(content="", reasoning_content='{"stray": 1}')
        assert content_with_reasoning_fallback(message, {"type": "text"}) == ""
